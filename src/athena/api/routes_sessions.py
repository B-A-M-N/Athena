"""Session, model, capability, and readiness handlers (Athena D-1 extraction).

Moved verbatim from :mod:`athena.api.app` at the route-domain boundary.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.api.app import HTTPError, _status_for_error, json_response
from athena.api.serial import _get_status, _get_task_id, _iso, _maybe_result, _serializable  # noqa: F401


def _list_sessions_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        try:
            sessions = await service.list_sessions()
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"sessions": _serializable(sessions)}, status=200)

    return handler


def _resume_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        session_id = request.path_params["session_id"]
        body = await request.json()
        prompt = (body or {}).get("prompt")
        try:
            task = await service.resume(session_id, prompt=prompt)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"task_id": _get_task_id(task), "session_id": session_id}, status=200)

    return handler


def _get_session_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        session_id = request.path_params["session_id"]
        try:
            sessions = await service.list_sessions()
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        match = next(
            (
                item
                for item in sessions
                if str(item.get("id") if isinstance(item, Mapping) else getattr(item, "id", ""))
                == session_id
            ),
            None,
        )
        if match is None:
            raise HTTPError(404, "session_not_found", f"session {session_id!r} not found")
        return json_response({"session": _serializable(match)})

    return handler


def _close_session_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        session_id = request.path_params["session_id"]
        try:
            closed = await service.close_session(session_id)
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        if not closed:
            raise HTTPError(404, "session_not_found", f"session {session_id!r} not found")
        return json_response({"session_id": session_id, "closed": True}, status=200)

    return handler


def _models_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        registry = getattr(service, "_model_registry", None)
        if registry is None:
            return json_response({"models": []})
        try:
            models = await registry.list_models()
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"models": _serializable(models)})

    return handler


def _capabilities_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        registry = getattr(service, "_registry", None)
        try:
            descriptors = registry.list_descriptors() if registry is not None else []
        except Exception as exc:  # noqa: BLE001
            raise _status_for_error(exc)
        return json_response({"capabilities": _serializable(descriptors)})

    return handler


def _health_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        started = bool(getattr(service, "_started", False))
        database_ok = getattr(service, "_db", None) is not None
        database_error = None
        db = getattr(service, "_db", None)
        if database_ok and db is not None:
            try:
                await db.fetch_one("SELECT 1")
            except Exception as exc:  # noqa: BLE001 - readiness must expose DB failure
                database_ok = False
                database_error = str(exc)
        worker = getattr(service, "_worker", None)
        worker_health = worker.health() if worker is not None and hasattr(worker, "health") else {}
        refresh_profile = getattr(service, "refresh_capability_profile", None)
        if callable(refresh_profile):
            try:
                refreshed = refresh_profile()
                if inspect.isawaitable(refreshed):
                    await refreshed
            except Exception:
                # runtime_health below remains the diagnostic source; the
                # readiness predicate will fail closed on the resulting state.
                pass
        runtime_health = service.runtime_health() if hasattr(service, "runtime_health") else {}
        scheduler = getattr(service, "_scheduler", None)
        scheduler_health = runtime_health.get("scheduler") or (
            scheduler.health() if scheduler is not None and hasattr(scheduler, "health") else {}
        )
        scheduler_running = scheduler is not None and bool(
            getattr(scheduler, "is_running", lambda: False)()
        )
        scheduler_state = str(scheduler_health.get("health") or "")
        startup = service.startup_health() if hasattr(service, "startup_health") else None
        capability_profile = runtime_health.get("capability_profile") or {}
        resources = runtime_health.get("resources") or {}
        execution_recovery = runtime_health.get("execution_recovery") or {}
        provider_recovery = runtime_health.get("provider_outcome_recovery") or {}
        # Legacy duck-typed services do not expose this diagnostic yet; the
        # concrete AthenaService always does and therefore fails closed there.
        provider_recovery_state = str(
            provider_recovery.get("state") or ("ready" if not provider_recovery else "unknown")
        )
        execution_recovery_state = execution_recovery.get(
            "state", getattr(service, "_recovery_status", "healthy")
        )
        # Optional startup integrations may be degraded while the core
        # service remains ready. Required profile/resource failures are live
        # contract failures and therefore gate new work and readiness.
        startup_ok = startup is None or startup.get("status") in {"ok", "degraded"}
        checks = {
            "service": started,
            "database": database_ok,
            "worker": (
                getattr(service, "_worker_task", None) is not None
                and not getattr(service._worker_task, "done", lambda: True)()
            ),
            "scheduler": (
                scheduler_running
                and (not scheduler_health or scheduler_state in {"healthy", "recovering"})
            ),
            "providers": _providers_ready(getattr(service, "_model_registry", None)),
            "worker_persistence": worker_health.get("status", "ok") == "ok",
            "recovery": getattr(service, "_recovery_status", "healthy") in {"healthy", "recovered"},
            "provider_outcome_recovery": provider_recovery_state == "ready",
            "capability_profile": capability_profile.get("status", "ok") == "ok",
            "resource_teardown": resources.get("unresolved_count", 0) == 0,
            "execution_recovery": execution_recovery_state in {"healthy", "recovered"},
        }
        if startup is not None:
            checks["startup"] = startup_ok
        ready = all(checks.values())
        details = {
            "checks": checks,
            "worker": worker_health,
            "scheduler": scheduler_health,
            "subsystems": runtime_health,
            "provider_readiness": _provider_readiness(getattr(service, "_model_registry", None)),
        }
        if startup is not None:
            details["startup"] = startup
        if database_error is not None:
            details["database_error"] = database_error
        return json_response(
            {"status": "ok" if ready else "degraded", **details},
            status=200 if ready else 503,
        )

    return handler


def _providers_ready(registry: Any) -> bool:
    """Return provider readiness without relying on object truthiness."""
    if registry is None:
        return False
    readiness = getattr(registry, "readiness", None)
    if callable(readiness):
        try:
            return readiness().get("state") == "ready"
        except Exception:
            return False
    names = getattr(registry, "names", None)
    if callable(names):
        return bool(names())
    # Preserve compatibility with small transport-test doubles that expose a
    # truthy registry object but no ProviderRegistry.names() method.
    return bool(registry)


def _provider_readiness(registry: Any) -> dict[str, Any]:
    if registry is None:
        return {"state": "unconfigured", "providers": {}}
    readiness = getattr(registry, "readiness", None)
    if callable(readiness):
        try:
            value = readiness()
            return dict(value) if isinstance(value, dict) else {"state": "unverified"}
        except Exception as exc:
            return {"state": "degraded", "error": str(exc), "providers": {}}
    names = getattr(registry, "names", None)
    return {
        "state": "configured" if callable(names) and names() else "unconfigured",
        "providers": {},
    }


def _live_handler(service: Any) -> Any:
    async def handler(request: Any) -> Any:
        return json_response({"status": "alive"}, status=200)

    return handler


def _ready_handler(service: Any) -> Any:
    return _health_handler(service)


# ------------------------------------------------------------------------ #
# Factory
# ------------------------------------------------------------------------ #
