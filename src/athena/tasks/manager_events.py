"""Task-manager event and serialization helpers."""

from __future__ import annotations

import hashlib
import json
from typing import Any

from athena.protocol.tasks import FINAL_STATUSES, TaskSpec, TaskStatus

__all__ = ["_lifecycle_event_id", "_event_type", "_child_lifecycle_payload", "_observer_key", "_ref_kv", "_art", "_mut"]


def _lifecycle_event_id(task: TaskSpec, status: TaskStatus, payload: dict[str, Any]) -> str | None:
    """Stable identity for one terminal lifecycle transition.

    The id is derived from the *identity* of the transition, not from
    incidental detail.  ``reason`` and ``failure`` describe how a run ended
    and may legitimately differ between the first terminal write and a
    restart-time reconciliation of the same task; including them would make
    the same logical transition look like two conflicting events.

    Non-terminal statuses stay id-less: those genuinely repeat.
    """
    if status not in FINAL_STATUSES:
        return None
    identity = {
        "task_id": task.id,
        "status": status.value,
        "causal": payload.get("_causal"),
        "self_host_phase": payload.get("self_host_phase"),
        "trigger_event": payload.get("trigger_event"),
    }
    digest = hashlib.sha256(
        json.dumps(identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"task-lifecycle:{task.id}:{status.value}:{digest}"


def _event_type(status: TaskStatus) -> str:
    return {
        TaskStatus.CREATED: "TaskCreated",
        TaskStatus.RUNNING: "TaskStarted",
        TaskStatus.WAITING_APPROVAL: "ApprovalRequested",
        TaskStatus.PARTIAL: "TaskPartial",
        TaskStatus.COMPLETE: "TaskCompleted",
        TaskStatus.FAILED: "TaskFailed",
        TaskStatus.CANCELLED: "TaskCancelled",
        TaskStatus.INTERRUPTED: "TaskInterrupted",
        TaskStatus.BLOCKED: "TaskBlocked",
        TaskStatus.QUEUED: "TaskQueued",
        TaskStatus.RECOVERY_REQUIRED: "TaskRecoveryRequired",
    }.get(status, "TaskStateChanged")


def _child_lifecycle_payload(task: TaskSpec, status: TaskStatus) -> dict[str, str | None]:
    """Build the bounded cross-stream child lifecycle contract."""
    objective = str(task.objective or "")
    return {
        "child_task_id": task.id,
        "parent_task_id": task.parent_task_id,
        "session_id": task.session_id,
        "status": status.value,
        "objective": objective[:512] + ("…" if len(objective) > 512 else ""),
    }


def _observer_key(observer: Any, index: int) -> str:
    owner = getattr(observer, "__self__", None)
    module = getattr(owner, "__module__", None) or getattr(observer, "__module__", "")
    qualname = getattr(observer, "__qualname__", None) or getattr(
        observer, "__name__", type(observer).__name__
    )
    return f"{module}:{qualname}:{index}"


def _ref_kv(r: Any) -> dict:
    return {"kind": r.kind, "ref": r.ref, "source_id": r.source_id, "summary": r.summary}


def _art(a: Any) -> dict:
    return {"id": getattr(a, "id", ""), "uri": getattr(a, "uri", "")}


def _mut(m: Any) -> dict:
    return {
        "id": m.id,
        "resource": m.resource,
        "operation": m.operation,
        "reversible": m.reversible,
    }








