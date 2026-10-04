"""Execution-event construction for persistent worker sessions.

Split out of the session ``run`` methods in :mod:`athena.execution.runtimes` at
a real ownership boundary: those methods decide *when* to emit; this module
owns the shape of what is emitted.

Every helper here is total and mechanical, which is why they are shared rather
than inlined nine times. The one rule they encode is that stdout and stderr
are distinguished by the item's ``err`` flag and never merged -- a caller that
wants to treat worker stderr differently from its stdout needs the events to
stay separate.

``exit_event`` is the shared terminator: a non-zero exit code is a **failed**
execution with that code, and only a zero code produces a clean exit. Passing
``None`` as the code means the run timed out, which is reported as its own
status rather than being folded into "failed".
"""

from __future__ import annotations

from typing import Any

from athena.protocol.execution import (
    ExecutionEvent,
    ExecutionEventType,
    ExecutionExitStatus,
)

__all__ = ["exit_event", "output_event", "stream_event"]


def stream_event(execution_id: str, *, is_err: bool) -> ExecutionEventType:
    """Return the event type for a worker output line."""
    return ExecutionEventType.STDERR if is_err else ExecutionEventType.STDOUT


def output_event(execution_id: str, item: Any) -> ExecutionEvent:
    """Project one worker output item into an execution event."""
    return ExecutionEvent(
        type=stream_event(execution_id, is_err=bool(item.get("err"))),
        execution_id=execution_id,
        data=item.get("text", ""),
    )


def exit_event(
    execution_id: str,
    *,
    exit_code: int | None,
) -> ExecutionEvent:
    """Project an exit code into a clean-exit or failed-exit event.

    ``None`` means the run timed out rather than completing.
    """
    if exit_code is None:
        return ExecutionEvent(
            type=ExecutionEventType.EXITED,
            execution_id=execution_id,
            exit_status=ExecutionExitStatus.TIMED_OUT,
            exit_code=None,
        )
    return ExecutionEvent(
        type=ExecutionEventType.EXITED,
        execution_id=execution_id,
        exit_status=(
            ExecutionExitStatus.EXITED if exit_code == 0 else ExecutionExitStatus.FAILED
        ),
        exit_code=exit_code,
    )
