"""HTTP API (§95 HTTP API).

This is a plain **interface** around :class:`~athena.service.service.AthenaService`
(BUILDSPEC §94). It contains no agent loop (INV-001), owns no session store
(INV-003) and is transport-neutral (INV-007): every HTTP request becomes a Task
via ``service.submit`` (BHV-002) and events stream out over SSE.

Starlette is an **optional** dependency. It is imported lazily so this module
can be imported without the ``api`` extra installed; the factory raises a clear
error if Starlette is missing.
"""

from __future__ import annotations

import base64
import binascii
import enum
import inspect
import json
import logging
import os
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any

from athena.state.task_submission_bindings import SubmissionIdentityConflict
from athena.state.execution_outcomes import (
    ExecutionProposalConflict,
    ExecutionTransitionConflict,
)

from athena.api.decoders import (
    DecodeError,
    decode_budget,
    decode_capability_policy,
    decode_criteria,
    decode_model_policy,
    decode_mutation_mode,
    decode_workspace,
)
from athena.protocol.tasks import AgentRequest, AutonomyLevel
from athena.api.serial import (  # noqa: F401
    HTTPError,
    _get_status,
    _get_task_id,
    _iso,
    _maybe_result,
    _serializable,
    _task_not_found,
    _trusted_principal,
)
from athena.state.execution_outcomes import ExecutionOutcomeConflict, ExecutionProposalUnknown

if TYPE_CHECKING:  # pragma: no cover - typing only, avoids forced runtime dep
    from athena.service.service import AthenaService  # noqa: F401

logger = logging.getLogger(__name__)

__all__ = ["HTTPError", "build_agent_request", "create_app", "json_response"]


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _loopback_client(host: object) -> bool:
    """Accept only loopback clients at the application boundary."""
    import ipaddress

    value = str(host or "").casefold().rstrip(".")
    if value == "localhost":
        return True
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        # In-process ASGI test transports often use a symbolic client name.
        # A real socket transport supplies an IP address and is checked below.
        return not value
    mapped = getattr(address, "ipv4_mapped", None)
    return bool(address.is_loopback or (mapped is not None and mapped.is_loopback))


class _LocalOnlyMiddleware:
    """Prevent an accidentally remote ASGI bind from exposing the operator API."""

    def __init__(self, app: Any) -> None:
        self.app = app

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") == "http":
            client = scope.get("client")
            host = client[0] if isinstance(client, (tuple, list)) and client else None
            if host is not None and not _loopback_client(host):
                from starlette.responses import JSONResponse

                response = JSONResponse(
                    {
                        "code": "local_only",
                        "message": "Athena's operator API accepts loopback clients only",
                    },
                    status_code=403,
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)


class _JSONEncoder(json.JSONEncoder):
    """JSON encoder that renders protocol objects (dataclasses, enums, etc.)."""

    def default(self, o: Any) -> Any:
        import dataclasses

        if isinstance(o, enum.Enum):
            return o.value
        if isinstance(o, datetime):
            return o.isoformat()
        if isinstance(o, Decimal):
            return float(o)
        if isinstance(o, Mapping):
            return dict(o)
        if dataclasses.is_dataclass(o) and not isinstance(o, type):
            return dataclasses.asdict(o)
        dict_method = getattr(o, "_asdict", None)
        if callable(dict_method):
            return self.default(dict_method())
        if hasattr(o, "__dict__"):
            return self.default(o.__dict__)
        return super().default(o)


def json_response(data: Any, *, status: int = 200) -> Any:
    """Build a Starlette JSON response without a hard dependency at import time.

    The JSON is serialized here so we control datetime/enum/Decimal rendering
    across framework versions; we hand the framework a pre-encoded string via
    ``Response`` (avoiding JSONResponse's re-serialization which double-encodes
    a string body).
    """
    from starlette.responses import Response

    body = json.dumps(data, cls=_JSONEncoder, ensure_ascii=False, allow_nan=False)
    return Response(
        content=body.encode("utf-8"),
        status_code=status,
        media_type="application/json",
    )


# ------------------------------------------------------------------------- #
# Request -> Task translation
# ------------------------------------------------------------------------- #
def build_agent_request(body: Mapping[str, Any]) -> AgentRequest:
    """Build an :class:`AgentRequest` from an HTTP JSON body.

    Invalid or missing required fields raise :class:`HTTPError` with a 400 so
    handlers stay thin.
    """
    body = dict(body or {})
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip():
        raise HTTPError(
            400, "validation_error", "field 'prompt' is required and must be a non-empty string"
        )

    autonomy = body.get("autonomy")
    autonomy_value: AutonomyLevel | None = None
    if autonomy is not None:
        if not isinstance(autonomy, str):
            raise HTTPError(400, "validation_error", "field 'autonomy' must be a string")
        try:
            autonomy_value = AutonomyLevel(autonomy)
        except ValueError:
            allowed = ", ".join(a.value for a in AutonomyLevel)
            raise HTTPError(
                400,
                "validation_error",
                f"field 'autonomy' must be one of: {allowed}",
            )

    metadata = body.get("metadata")
    if not isinstance(metadata, Mapping):
        metadata = {}

    task_id = body.get("task_id")
    if task_id is not None and not isinstance(task_id, str):
        raise HTTPError(400, "validation_error", "field 'task_id' must be a string or null")

    requested = body.get("requested_capabilities")
    if requested is not None and (
        not isinstance(requested, (list, tuple))
        or not all(isinstance(item, str) and item.strip() for item in requested)
    ):
        raise HTTPError(
            400,
            "validation_error",
            "field 'requested_capabilities' must be an array of non-empty strings",
        )

    raw_attachments = body.get("attachments", body.get("context_refs", ()))
    if raw_attachments is None:
        raw_attachments = ()
    if not isinstance(raw_attachments, (list, tuple)):
        raise HTTPError(400, "validation_error", "attachments must be an array")
    attachments: list[Any] = []
    for item in raw_attachments:
        if isinstance(item, str):
            attachments.append({"kind": "file", "ref": item})
        elif isinstance(item, Mapping):
            if not item.get("ref") and not item.get("uri"):
                raise HTTPError(400, "validation_error", "each attachment needs ref or uri")
            attachments.append(dict(item))
        else:
            raise HTTPError(400, "validation_error", "each attachment must be an object or string")

    try:
        workspace = decode_workspace(body.get("workspace"))
        capability_policy = (
            None
            if body.get("capability_policy") is None
            else decode_capability_policy(body.get("capability_policy"))
        )
        resource_budget = decode_budget(body.get("resource_budget"))
        model_policy = decode_model_policy(body.get("model_policy"))
        mutation_mode = decode_mutation_mode(body.get("mutation_mode"))
        acceptance_criteria = decode_criteria(body.get("acceptance_criteria"))
    except DecodeError as exc:
        raise HTTPError(400, "validation_error", str(exc))

    deadline = body.get("deadline")
    if deadline is not None:
        if not isinstance(deadline, str):
            raise HTTPError(
                400, "validation_error", "field 'deadline' must be an ISO string or null"
            )
        try:
            deadline = datetime.fromisoformat(deadline)
        except ValueError as exc:
            raise HTTPError(
                400, "validation_error", "field 'deadline' must be an ISO datetime"
            ) from exc

    return AgentRequest(
        prompt=prompt,
        session_id=body.get("session_id"),
        task_id=task_id,
        autonomy=autonomy_value,
        workspace=workspace,
        model_policy=model_policy,
        capability_policy=capability_policy,
        resource_budget=resource_budget,
        deadline=deadline,
        mutation_mode=mutation_mode,
        acceptance_criteria=acceptance_criteria,
        attachments=tuple(attachments),
        requested_capabilities=(frozenset(requested) if requested is not None else None),
        metadata=dict(metadata),
    )


# ------------------------------------------------------------------------- #
# Error mapping (service errors -> HTTP status)
# ------------------------------------------------------------------------- #
def _status_for_error(exc: BaseException) -> HTTPError:
    """Map an AthenaService/AthenaError into an HTTPError with a status."""
    from athena.protocol import errors as errs

    code = getattr(exc, "code", "internal_error")
    message = getattr(exc, "message", str(exc))
    data = dict(getattr(exc, "data", {}) or {})

    if isinstance(exc, errs.IllegalStateTransition):
        return HTTPError(409, code, message, **data)
    if isinstance(exc, errs.ServiceNotReady):
        return HTTPError(503, code, message, **data)
    if isinstance(exc, errs.Cancelled):
        return HTTPError(409, code, message, **data)
    if isinstance(exc, errs.ProviderError):
        return HTTPError(502, code, message, **data)
    if isinstance(exc, errs.ExecutionError):
        return HTTPError(502, code, message, **data)
    if isinstance(exc, errs.CapabilityError):
        return HTTPError(502, code, message, **data)
    if isinstance(exc, errs.PolicyDenied):
        return HTTPError(403, code, message, **data)
    if isinstance(exc, errs.ApprovalExpired):
        return HTTPError(409, code, message, **data)
    if isinstance(exc, errs.RecoveryError):
        return HTTPError(503, code, message, **data)
    if isinstance(exc, errs.RequestCancelled):
        return HTTPError(409, code, message, **data)
    if isinstance(exc, errs.TaskError):
        return HTTPError(409, code, message, **data)

    status = getattr(exc, "http_status", None)
    if status is not None:
        return HTTPError(int(status), code, message, **data)
    return HTTPError(500, code, message, **data)


def _canonical_request_digest(agent_request: AgentRequest) -> str:
    """AVI-R89-005: the COMPLETE canonical request identity.

    Serializes EVERY decoded request field capable of affecting model
    selection, workspace scope, capability policy, resource limits,
    mutation authority and execution behavior — derived from the decoded
    :class:`AgentRequest` itself, never a second hand-selected projection.
    Identical work must reproduce it exactly to adopt a submission.
    """
    from athena.state.task_submission_bindings import request_digest

    def plain(value: Any) -> Any:
        if isinstance(value, Mapping):
            return {str(k): plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
        if isinstance(value, (list, tuple, frozenset, set)):
            return [plain(item) for item in value]
        if isinstance(value, (str, int, float, bool)) or value is None:
            return value
        if isinstance(value, datetime):
            return value.isoformat()
        # Typed policy objects and dataclasses: their full field maps.
        return {
            field: plain(getattr(value, field))
            for field in sorted(getattr(type(value), "__dataclass_fields__", {}))
        } or str(value)

    return request_digest(plain(agent_request))


def _submit_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        body = await request.json()
        submission_id = body.get("submission_id") if isinstance(body, Mapping) else None
        if submission_id is not None and (
            not isinstance(submission_id, str) or not submission_id.strip()
        ):
            raise HTTPError(
                400, "validation_error", "field 'submission_id' must be a non-empty string"
            )
        # AVI-R89-004: the handler is a thin translation boundary. ONE
        # idempotent admission operation reserves the submission identity,
        # creates the task and binds them — the reservation commit is the
        # canonical admission arbitrator, so two concurrent identical
        # submissions produce ONE task (the loser adopts the original) and
        # conflicting reuse of the identity returns 409.
        agent_request = build_agent_request(body)
        try:
            if submission_id:
                principal_id = _trusted_principal(request)
                receipt = await service.submit_idempotent(
                    agent_request,
                    submission_id=submission_id,
                    request_digest=_canonical_request_digest(agent_request),
                    principal_id=principal_id,
                    wait=False,
                )
                # AVI-R90-004: an explicit PENDING disposition means the
                # submission identity is reserved but its task row does not
                # exist yet and the caller did NOT take over admission.
                # Surface it as an explicit retriable 503 (never a silent
                # 202 with a fabricated id).
                if receipt.get("pending"):
                    raise HTTPError(
                        503,
                        "submission_pending",
                        f"submission {submission_id!r} is reserved but its admission is still "
                        "outstanding; retry after reconciliation completes",
                        task_id=receipt["task_id"],
                        pending=True,
                    )
                task = receipt["task"]
                task_id = receipt["task_id"]
                reconciled = bool(receipt["reconciled"])
            else:
                task = await service.submit(agent_request, wait=False)
                task_id = _get_task_id(task)
                reconciled = False
        except SubmissionIdentityConflict as conflict:
            raise HTTPError(409, "submission_conflict", str(conflict)) from conflict
        except HTTPError:
            raise
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        session_id = getattr(task, "session_id", None) or agent_request.session_id
        return json_response(
            {"task_id": task_id, "session_id": session_id, "status": "QUEUED", **({"reconciled": True} if reconciled else {})},
            status=202,
        )

    return handler


def _get_task_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        try:
            task = await service.get_task(task_id)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        if task is None:
            raise _task_not_found(task_id)
        return json_response(
            {
                "task": {
                    "task_id": _get_task_id(task),
                    "status": _get_status(task),
                    "created_at": _iso(getattr(task, "created_at", None)),
                },
                "result": _maybe_result(task),
            }
        )

    return handler


def _get_result_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        try:
            result = await service.get_result(task_id)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        if result is None:
            try:
                task_status = await _task_status(service, task_id)
            except Exception:  # noqa: BLE001 - status polling is best effort
                task_status = None
            if task_status is None:
                raise _task_not_found(task_id)
            raise HTTPError(409, "result_not_ready", f"result not ready for task {task_id!r}")
        return json_response({"result": result}, status=200)

    return handler


def _cancel_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        try:
            await service.cancel(task_id)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"task_id": task_id, "status": "cancelled"}, status=200)

    return handler


def _interrupt_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        try:
            await service.interrupt(task_id)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"task_id": task_id, "status": "interrupted"}, status=200)

    return handler


def _steer_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        body = await request.json()
        if not isinstance(body, Mapping) or not isinstance(body.get("text"), str):
            raise HTTPError(400, "validation_error", "field 'text' must be a string")
        source_task_id = body.get("source_task_id")
        if source_task_id is not None and not isinstance(source_task_id, str):
            raise HTTPError(400, "validation_error", "field 'source_task_id' must be a string")
        try:
            record = await service.steer_task(
                task_id,
                body["text"],
                source_task_id=source_task_id,
            )
        except ValueError as exc:
            raise HTTPError(400, "validation_error", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        return json_response({"steering": _serializable(record)}, status=202)

    return handler


def _list_approvals_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        # W4.1: Aviarchy's unified AttentionCenter projects Athena delegate
        # approvals — the SAME pending records the approve endpoint resolves.
        interaction = getattr(service, "_interaction", None)
        approvals = getattr(getattr(interaction, "_ports", None), "store_approvals", None)
        if approvals is None:
            return json_response({"approvals": []})
        task_filter = request.query_params.get("task_id")
        pending = await approvals.list_pending()
        if task_filter is not None:
            pending = [rec for rec in pending if rec.get("task_id") == task_filter]
        return json_response({
            "approvals": _serializable([
                {
                    "approval_id": rec.get("id"),
                    "task_id": rec.get("task_id"),
                    "tool": (rec.get("metadata") or {}).get("tool") or (rec.get("metadata") or {}).get("capability"),
                    "reason": (rec.get("metadata") or {}).get("reason"),
                    "risk": (rec.get("metadata") or {}).get("risk"),
                    "created_at": rec.get("created_at"),
                }
                for rec in pending
            ])
        })

    return handler


def _approve_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        approval_id = request.path_params["approval_id"]
        body = await request.json()
        # P1-57: approval is security-sensitive. Require an actual JSON
        # boolean; string "false" must never coerce to True.
        granted = body.get("granted")
        if not isinstance(granted, bool):
            return json_response({"error": "'granted' must be a JSON boolean"}, status=400)
        scope = body.get("scope")
        if scope is not None and not isinstance(scope, str):
            return json_response({"error": "'scope' must be a string or null"}, status=400)
        try:
            await service.approve(approval_id, granted=granted, scope=scope)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"approval_id": approval_id, "granted": granted}, status=200)

    return handler


def create_app(service: Any = None) -> Any:
    """Build the Starlette ASGI application bound to ``service``.

    ``service`` must be an :class:`~athena.service.service.AthenaService` (or a
    compatible duck-type). Starlette is imported lazily; if it is not installed
    an import error with a clear message is raised.
    """
    if service is None:
        try:
            # Default discovery: build the in-memory AthenaService the way the
            # task-recommended smoke path does.
            from athena.service.service import AthenaService

            service = AthenaService.in_memory()
        except ImportError as exc:
            raise HTTPError(
                500,
                "service_unavailable",
                "no AthenaService provided and `athena.service.athena_service` is not importable",
            ) from exc

    try:
        from starlette.applications import Starlette
        from starlette.routing import Route
    except ImportError as exc:  # pragma: no cover - optional dependency
        raise RuntimeError(
            "Starlette is required to serve the HTTP API. Install Athena's "
            "base dependencies before starting the API."
        ) from exc

    from athena.api.routes_integrations import (
        _close_inference_liability_handler,
        _events_handler,
        _execution_outcomes_handler,
        _execution_proposals_handler,
        _get_inference_recovery_handler,
        _input_handler,
        _list_inference_recoveries_handler,
        _resolve_inference_recovery_handler,
    )
    from athena.api.routes_sessions import (
        _capabilities_handler,
        _close_session_handler,
        _get_session_handler,
        _health_handler,
        _live_handler,
        _list_sessions_handler,
        _models_handler,
        _ready_handler,
        _resume_handler,
    )
    from athena.api.routes_voice import (
        _task_voice_handler,
        _voice_health_handler,
        _voice_synthesize_handler,
        _voice_transcribe_handler,
        _voice_turn_handler,
    )

    routes = [
        Route("/v1/tasks", _submit_handler(service), methods=["POST"]),
        Route("/v1/tasks/{task_id}", _get_task_handler(service), methods=["GET"]),
        Route("/v1/tasks/{task_id}/result", _get_result_handler(service), methods=["GET"]),
        Route(
            "/v1/inference-recoveries", _list_inference_recoveries_handler(service), methods=["GET"]
        ),
        Route(
            "/v1/inference-recoveries/{attempt_id}",
            _get_inference_recovery_handler(service),
            methods=["GET"],
        ),
        Route(
            "/v1/inference-recoveries/{attempt_id}",
            _resolve_inference_recovery_handler(service),
            methods=["POST"],
        ),
        Route(
            "/v1/inference-recoveries/{attempt_id}/liability",
            _close_inference_liability_handler(service),
            methods=["POST"],
        ),
        Route("/v1/tasks/{task_id}/voice", _task_voice_handler(service), methods=["POST"]),
        Route("/v1/tasks/{task_id}/cancel", _cancel_handler(service), methods=["POST"]),
        Route("/v1/tasks/{task_id}/interrupt", _interrupt_handler(service), methods=["POST"]),
        Route("/v1/tasks/{task_id}/steer", _steer_handler(service), methods=["POST"]),
        Route("/v1/tasks/{task_id}/events", _events_handler(service), methods=["GET"]),
        Route(
            "/v1/tasks/{task_id}/execution-outcomes",
            _execution_outcomes_handler(service),
            methods=["POST"],
        ),
        Route(
            "/v1/tasks/{task_id}/execution-proposals",
            _execution_proposals_handler(service),
            methods=["POST"],
        ),
        Route("/v1/tasks/{task_id}/input", _input_handler(service), methods=["POST"]),
        Route("/v1/approvals", _list_approvals_handler(service), methods=["GET"]),
        Route("/v1/approvals/{approval_id}", _approve_handler(service), methods=["POST"]),
        Route("/v1/sessions", _list_sessions_handler(service), methods=["GET"]),
        Route("/v1/sessions/{session_id}", _get_session_handler(service), methods=["GET"]),
        Route("/v1/sessions/{session_id}", _close_session_handler(service), methods=["DELETE"]),
        Route("/v1/sessions/{session_id}/resume", _resume_handler(service), methods=["POST"]),
        Route("/v1/models", _models_handler(service), methods=["GET"]),
        Route("/v1/voice", _voice_health_handler(service), methods=["GET"]),
        Route("/v1/voice/transcribe", _voice_transcribe_handler(service), methods=["POST"]),
        Route("/v1/voice/turn", _voice_turn_handler(service), methods=["POST"]),
        Route("/v1/voice/synthesize", _voice_synthesize_handler(service), methods=["POST"]),
        Route("/v1/capabilities", _capabilities_handler(service), methods=["GET"]),
        Route("/v1/health", _health_handler(service), methods=["GET"]),
        Route("/v1/live", _live_handler(service), methods=["GET"]),
        Route("/v1/ready", _ready_handler(service), methods=["GET"]),
    ]

    app = Starlette(routes=routes, lifespan=_lifespan(service))
    _install_exception_handlers(app)
    # Keep local-only policy in the app itself as well as in the canonical
    # uvicorn runner. Embedders that preserve the socket client address cannot
    # accidentally turn an unauthenticated operator surface into a network API.
    return _LocalOnlyMiddleware(app)


def _lifespan(service: Any) -> Any:
    """Starlette lifespan that starts/stops the bound AthenaService.

    The default in-memory service built by ``create_app`` is never started
    otherwise (P1-40), so enabling it in the ASGI lifespan is what makes requests
    reach a fully initialised service. The start is a no-op when the caller has
    already started the service (idempotent); absence of the methods is tolerated
    so a minimal duck-type service can still be served.
    """

    from collections.abc import AsyncIterator
    from contextlib import asynccontextmanager

    @asynccontextmanager
    async def _manager(_app: Any = None) -> AsyncIterator[None]:
        start = getattr(service, "start", None)
        if callable(start):
            await start()
        try:
            yield
        finally:
            stop = getattr(service, "stop", None)
            if callable(stop):
                try:
                    await stop()
                except Exception:
                    logger.exception("error stopping AthenaService during shutdown")

    return _manager


def _install_exception_handlers(app: Any) -> None:
    """Register a JSON error handler for HTTPError and generic exceptions."""
    from starlette.requests import Request

    async def http_error_handler(request: Request, exc: HTTPError) -> Any:
        return json_response(exc.body(), status=exc.status)

    async def generic_error_handler(request: Request, exc: Exception) -> Any:
        logger.exception("unhandled error handling %s %s", request.method, request.url.path)
        return json_response(
            {"code": "internal_error", "message": "internal error"},
            status=500,
        )

    app.add_exception_handler(HTTPError, http_error_handler)
    app.add_exception_handler(Exception, generic_error_handler)


# ------------------------------------------------------------------------- #
# Small helpers
# ------------------------------------------------------------------------- #
