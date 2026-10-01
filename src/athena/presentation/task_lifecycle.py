"""Task and execution lifecycle reduction for the canonical projection."""

from __future__ import annotations

from collections import deque
from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from athena.presentation.text import sanitize_terminal_text
from athena.protocol.failure import FailureInfo

if TYPE_CHECKING:
    from athena.presentation.projection import ProjectionState

__all__ = [
    "prune_executions",
    "prune_tasks",
    "reduce_execution",
    "reduce_task",
    "reduce_task_lifecycle",
]


def reduce_task_lifecycle(state: ProjectionState, etype: str, payload: Mapping[str, Any]) -> None:
    """Reset per-turn transient state when a new task lifecycle begins."""
    if etype not in {"TaskCreated", "TaskQueued", "TaskStarted"}:
        return
    # A new task begins with no live operation. Completed operation
    # history remains available, but must never reappear as live.
    state.active_operation_id = None
    state.diagnostics.clear()
    state.verification_checks.clear()
    state.verification_status = ""
    state.stream.clear()
    state.stream_partial = ""
    state._stream_partial_truncated = False
    state.failure_reason = ""
    state.failure_stage = ""
    state.failure_info = FailureInfo()
    state.attention = False
    state.mark_mutated()


def reduce_task(state: ProjectionState, event_type: str, payload: Mapping[str, Any]) -> None:
    """Project task lifecycle facts into one stable runtime namespace."""
    raw_id = (
        payload.get("child_task_id") or payload.get("task_id") or payload.get("_event_task_id")
    )
    task_id = state._task_key(raw_id)
    if not task_id:
        return
    parent = state._task_key(payload.get("parent_task_id") or payload.get("parent_id"))
    existing = state.tasks.get(task_id, {})
    status_by_event = {
        "TaskCreated": "created",
        "TaskQueued": "queued",
        "TaskStarted": "running",
        "TaskCompleted": "complete",
        "TaskPartial": "partial",
        "TaskFailed": "failed",
        "TaskBlocked": "blocked",
        "TaskCancelled": "cancelled",
        "TaskInterrupted": "interrupted",
        "TaskRecoveryRequired": "recovery_required",
        "ChildTaskCreated": "created",
        "ChildTaskCompleted": "complete",
    }
    status = status_by_event.get(event_type)
    if event_type == "TaskStateChanged":
        status = sanitize_terminal_text(payload.get("status") or payload.get("to") or "changed")
    if event_type in {"DelegationStarted", "BackgroundTaskStarted"}:
        status = "running"
    if event_type in {"BackgroundTaskCompleted"}:
        status = "complete"
    if event_type in {"BackgroundTaskFailed"}:
        status = "failed"
    state.tasks[task_id] = {
        "label": sanitize_terminal_text(
            payload.get("objective") or payload.get("name") or existing.get("label") or task_id
        ),
        "status": status or existing.get("status") or "observed",
        "parent_id": parent or existing.get("parent_id"),
    }
    state._touch(state._task_order, task_id)
    prune_tasks(state)


def reduce_execution(state: ProjectionState, event_type: str, payload: Mapping[str, Any]) -> None:
    """Project execution lifecycle into the operation's runtime child."""
    execution_id = sanitize_terminal_text(payload.get("execution_id") or "").strip()
    if not execution_id:
        return
    existing = state.executions.get(execution_id, {})
    status = {
        "ExecutionStarted": "running",
        "ExecutionExited": "complete" if payload.get("exit_code") in (None, 0) else "failed",
        "ExecutionTimedOut": "timed out",
        "ExecutionInterrupted": "interrupted",
    }.get(event_type)
    call_id = sanitize_terminal_text(payload.get("call_id") or "").strip()
    task_id = state._task_key(payload.get("_event_task_id"))
    state.executions[execution_id] = {
        "label": sanitize_terminal_text(
            payload.get("runtime") or existing.get("label") or execution_id
        ),
        "status": status or existing.get("status") or "observed",
        # A call id is the canonical operation identity in the event
        # stream. Fall back to the task only for externally replayed
        # execution events that omit it.
        "parent_id": call_id
        or existing.get("parent_id")
        or (f"task:{task_id}" if task_id else None),
    }
    state._touch(state._execution_order, execution_id)
    prune_executions(state)


def prune_tasks(state: ProjectionState) -> None:
    active = {
        key
        for key, value in state.tasks.items()
        if value.get("status") in {"created", "queued", "running", "approval", "approved"}
    }
    from athena.presentation.projection import _MAX_TASKS

    keep = active | set(list(state._task_order)[-_MAX_TASKS:])
    for key in tuple(state.tasks):
        if key not in keep:
            state.tasks.pop(key, None)
    state._task_order = deque(key for key in state._task_order if key in state.tasks)


def prune_executions(state: ProjectionState) -> None:
    active = {
        key
        for key, value in state.executions.items()
        if value.get("status") in {"running", "observed"}
    }
    from athena.presentation.projection import _MAX_EXECUTIONS

    keep = active | set(list(state._execution_order)[-_MAX_EXECUTIONS:])
    for key in tuple(state.executions):
        if key not in keep:
            state.executions.pop(key, None)
    state._execution_order = deque(
        key for key in state._execution_order if key in state.executions
    )
    for execution_id in tuple(state.execution_to_operation):
        if execution_id not in state.executions:
            state.execution_to_operation.pop(execution_id, None)
