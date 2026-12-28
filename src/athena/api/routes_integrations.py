"""Aviarchy integration + SSE handlers (Athena D-1 extraction).

Moved verbatim from :mod:`athena.api.app` at the route-domain boundary:
``/v1/tasks/{id}/events`` SSE, execution proposals/outcomes (AVI-R88/89/90),
and inference-recovery lifecycle handlers.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.api.app import HTTPError, _status_for_error, json_response
from athena.state.execution_outcomes import (
    ExecutionOutcomeConflict,
    ExecutionProposalConflict,
    ExecutionProposalUnknown,
    ExecutionTransitionConflict,
)
from athena.api.serial import (  # noqa: F401
    _get_status,
    _get_task_id,
    _iso,
    _maybe_result,
    _serializable,
    _task_not_found,
)


def _events_handler(service: Any) -> Any:
    from .sse import sse_stream
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        last_event_id = request.headers.get("last-event-id")
        return await sse_stream(service, task_id, last_event_id=last_event_id)
    return handler
# AVI-R88-009: `outcome-unknown` is a FIRST-CLASS disposition — an
# admission whose execution outcome is unknown is an unresolved lifecycle
# record, never a terminal failure. Athena keeps it unresolved until an
# authoritative reconciliation delivers the eventual outcome.
_ALLOWED_DISPOSITIONS = frozenset({"completed", "failed", "cancelled", "outcome-unknown"})
def _execution_proposals_handler(service: Any) -> Any:
    """AVI-R88-012: register the proposal-to-execution relationship at
    admission time. Outcome ingestion resolves THIS exact relationship."""
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        body = await request.json()
        if not isinstance(body, Mapping):
            raise HTTPError(400, "validation_error", "the request body must be a JSON object")
        if body.get("version") != 1:
            raise HTTPError(400, "validation_error", "field 'version' must be 1")
        proposal_id = body.get("proposal_id")
        if not isinstance(proposal_id, str) or not proposal_id.strip():
            raise HTTPError(400, "validation_error", "field 'proposal_id' is required and must be a non-empty string")
        execution_id = body.get("execution_id")
        if execution_id is not None and not isinstance(execution_id, str):
            raise HTTPError(400, "validation_error", "field 'execution_id' must be a string or null")
        try:
            registration = await service.register_execution_proposal(
                task_id=task_id,
                proposal_id=proposal_id,
                execution_id=execution_id,
            )
        except KeyError:
            raise _task_not_found(task_id)
        except ExecutionProposalConflict as exc:
            # AVI-R89-010: a proposal registered against different work is
            # a CONFLICT — the relationship is immutable.
            raise HTTPError(409, "proposal_relationship_conflict", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        # AVI-R89-010: the receipt names the relationship ACTUALLY
        # committed by the repository, never a reconstruction of the
        # request.
        return json_response(
            {
                "task_id": registration.get("task_id"),
                "proposal_id": registration.get("proposal_id"),
                "execution_id": registration.get("execution_id"),
                "registered": True,
            },
            status=201,
        )
    return handler
def _execution_outcomes_handler(service: Any) -> Any:
    """AVI-R87-012: typed, idempotent external-execution outcome ingestion.
    Repeated identical delivery of one ``outcome_id`` returns the ORIGINAL
    authoritative receipt; conflicting reuse of the identity under different
    content is refused (409). The outcome must belong to an existing task.
    """
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        body = await request.json()
        if not isinstance(body, Mapping):
            raise HTTPError(400, "validation_error", "the request body must be a JSON object")
        version = body.get("version")
        if version != 1:
            raise HTTPError(400, "validation_error", "field 'version' must be 1")
        outcome_id = body.get("outcome_id")
        if not isinstance(outcome_id, str) or not outcome_id.strip():
            raise HTTPError(400, "validation_error", "field 'outcome_id' is required and must be a non-empty string")
        disposition = body.get("disposition")
        if disposition not in _ALLOWED_DISPOSITIONS:
            allowed = ", ".join(sorted(_ALLOWED_DISPOSITIONS))
            raise HTTPError(400, "validation_error", f"field 'disposition' must be one of: {allowed}")
        for field in ("summary", "proposal_id", "execution_id"):
            value = body.get(field)
            if value is not None and not isinstance(value, str):
                raise HTTPError(400, "validation_error", f"field '{field}' must be a string or null")
        # AVI-R90-010: the production client allocates and persists its own
        # immutable transition identity — the deterministic per-disposition
        # default remains, but an explicit identity is honored verbatim.
        transition_id = body.get("transition_id")
        if transition_id is not None and (not isinstance(transition_id, str) or not transition_id.strip()):
            raise HTTPError(400, "validation_error", "field 'transition_id' must be a non-empty string or null")
        for field in ("evidence", "artifacts"):
            value = body.get(field, [])
            if not isinstance(value, (list, tuple)):
                raise HTTPError(400, "validation_error", f"field '{field}' must be an array")
        try:
            receipt = await service.record_execution_outcome(
                task_id=task_id,
                outcome_id=outcome_id,
                transition_id=transition_id,
                proposal_id=body.get("proposal_id"),
                execution_id=body.get("execution_id"),
                disposition=disposition,
                summary=body.get("summary"),
                evidence=list(body.get("evidence") or []),
                artifacts=list(body.get("artifacts") or []),
            )
        except ExecutionOutcomeConflict as exc:
            raise HTTPError(409, "outcome_conflict", str(exc)) from exc
        except ExecutionProposalUnknown as exc:
            # AVI-R88-012: an outcome directed at an unrelated task or
            # proposal is refused even when the task id exists.
            raise HTTPError(409, "proposal_relationship_unknown", str(exc)) from exc
        except ExecutionTransitionConflict as exc:
            # AVI-R89-009: a contradictory terminal transition (an
            # execution that is already terminally settled, or conflicting
            # terminal content) is a VERDICT — the lifecycle is closed.
            raise HTTPError(409, "transition_conflict", str(exc)) from exc
        except KeyError:
            raise _task_not_found(task_id)
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        return json_response(
            {
                "task_id": task_id,
                "outcome_id": receipt["outcome_id"],
                "disposition": receipt["disposition"],
                "created": receipt.get("created", True),
                "received_at": receipt.get("received_at"),
                # AVI-R88-011: the receipt distinguishes "durably recorded"
                # from "visible in the event stream". A pending event is a
                # recoverable obligation, not an acknowledgement.
                "event_published": bool(receipt.get("event_published", True)),
                # AVI-R89-009: the immutable lifecycle transition the
                # outcome recorded for the execution.
                **({"transition": receipt["transition"]} if "transition" in receipt else {}),
                # AVI-R90-010: echo the client's allocated transition
                # identity when the client supplied one.
                **({"transition_id": transition_id} if transition_id else {}),
            },
            status=200,
        )
    return handler
def _list_inference_recoveries_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        task_id = request.query_params.get("task_id") or None
        try:
            rows = await service.list_provider_outcome_recoveries(task_id=task_id)
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        return json_response({"recoveries": _serializable(rows)})
    return handler
def _get_inference_recovery_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        attempt_id = request.path_params["attempt_id"]
        try:
            row = await service.get_provider_outcome_recovery(attempt_id)
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        if row is None:
            raise HTTPError(404, "inference_attempt_not_found", f"attempt {attempt_id!r} not found")
        return json_response({"recovery": _serializable(row)})
    return handler
def _resolve_inference_recovery_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        attempt_id = request.path_params["attempt_id"]
        body = await request.json()
        if not isinstance(body, Mapping):
            raise HTTPError(400, "validation_error", "a JSON object is required")
        resolution = body.get("resolution")
        note = body.get("note")
        if not isinstance(resolution, str) or not resolution.strip():
            raise HTTPError(400, "validation_error", "field 'resolution' is required")
        if not isinstance(note, str) or not note.strip():
            raise HTTPError(400, "validation_error", "field 'note' is required")
        provider_response_id = body.get("provider_response_id")
        if provider_response_id is not None and (
            not isinstance(provider_response_id, str) or not provider_response_id.strip()
        ):
            raise HTTPError(
                400,
                "validation_error",
                "field 'provider_response_id' must be a non-empty string or null",
            )
        actual_cost = body.get("actual_cost")
        if actual_cost is not None and (
            isinstance(actual_cost, bool) or not isinstance(actual_cost, (str, int, float))
        ):
            raise HTTPError(
                400,
                "validation_error",
                "field 'actual_cost' must be a Decimal-compatible number or string",
            )
        authorized_by = body.get("authorized_by")
        if authorized_by is not None and (
            not isinstance(authorized_by, str) or not authorized_by.strip()
        ):
            raise HTTPError(
                400,
                "validation_error",
                "field 'authorized_by' must be a non-empty string or null",
            )
        try:
            row = await service.resolve_provider_outcome(
                attempt_id,
                resolution=resolution,
                note=note,
                provider_response_id=provider_response_id,
                actual_cost=actual_cost,
                authorized_by=authorized_by,
            )
        except KeyError:
            raise HTTPError(404, "inference_attempt_not_found", f"attempt {attempt_id!r} not found")
        except ValueError as exc:
            raise HTTPError(400, "validation_error", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        return json_response({"recovery": _serializable(row)}, status=200)
    return handler
def _close_inference_liability_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        attempt_id = request.path_params["attempt_id"]
        body = await request.json()
        if not isinstance(body, Mapping) or not isinstance(body.get("note"), str):
            raise HTTPError(400, "validation_error", "a JSON object with a note is required")
        try:
            row = await service.close_provider_liability(attempt_id, note=body["note"])
        except KeyError:
            raise HTTPError(404, "inference_attempt_not_found", f"attempt {attempt_id!r} not found")
        except ValueError as exc:
            raise HTTPError(400, "validation_error", str(exc)) from exc
        except Exception as exc:  # noqa: BLE001 - thin translation boundary
            raise _status_for_error(exc)
        return json_response({"recovery": _serializable(row)}, status=200)
    return handler
def _input_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        task_id = request.path_params["task_id"]
        body = await request.json()
        if not isinstance(body, Mapping) or "input" not in body:
            raise HTTPError(400, "validation_error", "field 'input' is required")
        value = body["input"]
        try:
            provider = getattr(service, "provide_input", None)
            if callable(provider):
                outcome = await provider(task_id, value)
            else:
                task = await service.get_task(task_id)
                if task is None:
                    raise KeyError(task_id)
                outcome = await service.resume(getattr(task, "session_id", None), prompt=str(value))
        except KeyError:
            raise _task_not_found(task_id)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"task_id": _get_task_id(outcome), "accepted": True})
    return handler
