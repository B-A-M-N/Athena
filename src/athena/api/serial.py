"""Shared HTTP handler serialization helpers (Athena D-1 extraction).

Moved verbatim from :mod:`athena.api.app` so the route-domain modules and the
app factory share one canonical copy (no circular import: this module imports
nothing from ``app``).
"""

from __future__ import annotations

import enum
from collections.abc import Mapping
from datetime import datetime
from decimal import Decimal
from typing import Any

import os


class HTTPError(Exception):
    """An HTTP error with a status code, raised by thin handlers.

    Handlers stay thin and delegate to AthenaService; they translate the
    service-level outcome into an HTTP status here.
    """

    def __init__(self, status: int, code: str, message: str, **data: Any) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message
        self.data = data

    def body(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.data}


def _get_task_id(task: Any) -> str:
    if task is None:
        return ""
    if isinstance(task, str):
        return task
    for attr in ("task_id", "id"):
        value = getattr(task, attr, None)
        if value:
            return str(value)
    if isinstance(task, Mapping):
        for key in ("task_id", "id"):
            value = task.get(key)
            if value:
                return str(value)
    return str(task)


def _get_status(task: Any) -> Any:
    if task is None:
        return None
    value = getattr(task, "status", None)
    if value is None and isinstance(getattr(task, "metadata", None), Mapping):
        value = getattr(task, "metadata", {}).get("status")
    if value is None and isinstance(task, Mapping):
        value = task.get("status") or (task.get("metadata") or {}).get("status")
    if value is None:
        return None
    return getattr(value, "value", value)


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _maybe_result(task: Any) -> Any:
    """Return a result if the task already carries one, else None."""
    return getattr(task, "result", None)


async def _task_status(service: Any, task_id: str) -> Any:
    task = await service.get_task(task_id)
    if task is None:
        return None
    return _get_status(task)


def _serializable(value: Any) -> Any:
    """Best-effort conversion to a JSON-serializable structure."""
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, Mapping):
        return {str(k): _serializable(v) for k, v in value.items()}
    if isinstance(value, (tuple, list, set, frozenset)):
        return [_serializable(v) for v in value]
    if isinstance(value, enum.Enum):
        return value.value
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, Decimal):
        return float(value)
    record_method = getattr(value, "to_record", None)
    if callable(record_method):
        return _serializable(record_method())
    try:
        return _serializable(getattr(value, "__dict__", value))
    except Exception:  # noqa: BLE001 - serialization fallback must not mask output
        return str(value)


def _trusted_principal(request: Any) -> str:
    """AVI-R89-005: the actual integration principal for a submission.

    Deployments that front Athena with an authenticating proxy pass the
    trusted principal through the ``X-Athena-Principal`` header; the
    loopback operator surface (the only deployment this app serves
    directly) is the ``local`` principal. The header is trusted ONLY when
    the request carries the deployment's shared operator token, so a
    loopback page cannot forge another caller's identity.
    """
    header_principal = request.headers.get("x-athena-principal") if hasattr(request, "headers") else None
    if not header_principal or not str(header_principal).strip():
        return "local"
    token = getattr(request, "headers", {}).get("x-athena-token") if hasattr(request, "headers") else None
    expected = os.environ.get("ATHENA_OPERATOR_TOKEN", "").strip()
    if expected and token and str(token).strip() == expected:
        return str(header_principal).strip()
    return "local"


def _task_not_found(task_id: str) -> HTTPError:
    return HTTPError(404, "task_not_found", f"task {task_id!r} not found")


# ------------------------------------------------------------------------- #
# Handlers
# ------------------------------------------------------------------------- #

