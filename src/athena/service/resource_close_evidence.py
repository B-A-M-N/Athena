"""Typed resource-closure evidence normalization (audit F6).

Extracted from :mod:`athena.service.resource_finalizer` at a real ownership
boundary: building structured closure proof from heterogeneous resource-manager
return values is a projection concern, not a lifecycle-transition authority.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from athena.protocol.resources import TaskResourceCloseResult

__all__ = [
    "_close_evidence",
    "_last_error",
    "_ownership_identity",
    "_timestamp",
    "_unresolved_ids",
]


def _close_evidence(name: str, task_id: str, result: Any) -> dict[str, Any]:
    if isinstance(result, TaskResourceCloseResult):
        return result.to_dict()
    if result is None:
        # F6: absence of closure evidence is unknown, not confirmed. Persist
        # the unproven obligation so only affirmative proof allows publication.
        return {
            "task_id": task_id,
            "resource_type": name,
            "resource_ids": [],
            "closed_ids": [],
            "unproven": [{"resource_type": name, "reason": "no closure proof"}],
            "errors": [],
            "confirmed": False,
        }
    if hasattr(result, "closed_sessions"):
        remaining = tuple(getattr(result, "remaining_sessions", ()) or ())
        pending = tuple(getattr(result, "pending_runtime_cancellations", ()) or ())
        unproven = tuple(getattr(result, "unproven_process_kills", ()) or ())
        unproven_ids = [
            str(item.get("session_id") or item.get("resource_id") or "unknown") for item in unproven
        ]
        # P0-05: confirmation is derived from the complete unresolved set.
        # Remaining sessions and pending cancellations are unproven too;
        # a caller-reported True cannot override their presence.
        all_unproven = (
            [dict(item) for item in unproven]
            + [{"session_id": item, "kind": "remaining"} for item in remaining]
            + [{"runtime": item, "kind": "pending_cancellation"} for item in pending]
        )
        return {
            "task_id": task_id,
            "resource_type": name,
            "resource_ids": list(
                dict.fromkeys(
                    [str(item) for item in getattr(result, "closed_sessions", ())]
                    + [str(item) for item in remaining]
                    + unproven_ids
                )
            ),
            "closed_ids": [str(item) for item in getattr(result, "closed_sessions", ())],
            "unproven": all_unproven,
            "errors": [],
            "confirmed": bool(getattr(result, "confirmed", False)) and not all_unproven,
        }
    evidence = dict(getattr(result, "__dict__", {}) or {})
    evidence.setdefault("task_id", task_id)
    evidence.setdefault("resource_type", name)
    evidence.setdefault("resource_ids", [])
    evidence.setdefault("closed_ids", [])
    evidence.setdefault("unproven", [])
    evidence.setdefault("errors", [])
    evidence["confirmed"] = bool(getattr(result, "confirmed", False)) and not (
        evidence["unproven"] or evidence["errors"]
    )
    return evidence


def _timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def _last_error(evidence: dict[str, Any]) -> str:
    errors = evidence.get("errors") or evidence.get("unproven") or ()
    return str((errors[0] if errors else {}).get("error") or "resource teardown unproven")


def _unresolved_ids(evidence: dict[str, Any]) -> tuple[str, ...]:
    """Return only resource ids lacking proof, never ids already closed."""
    values: list[str] = []
    for item in (*evidence.get("unproven", ()), *evidence.get("errors", ())):
        if not isinstance(item, dict):
            continue
        value = (
            item.get("resource_id")
            or item.get("session_id")
            or item.get("runtime_session_id")
            or item.get("runtime")
            or item.get("pid")
        )
        if value is not None:
            values.append(str(value))
    if values:
        return tuple(dict.fromkeys(values))
    return tuple(str(value) for value in (evidence.get("resource_ids") or ("unknown",)))


def _ownership_identity(evidence: dict[str, Any]) -> dict[str, Any]:
    """Extract a PID-safe ownership tuple for operator reconciliation."""
    fields = {
        "pid",
        "process_start_identity",
        "pgid",
        "cgroup",
        "runtime_session_id",
        "session_id",
    }
    identity: dict[str, Any] = {}
    for item in (*evidence.get("unproven", ()), *evidence.get("errors", ())):
        if not isinstance(item, dict):
            continue
        for field in fields:
            if item.get(field) is not None:
                identity[field] = item[field]
    return identity
