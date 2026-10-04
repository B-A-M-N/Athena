"""Deciding whether a PID is currently one of this task's live runtimes.

Split out of :class:`~athena.execution.manager.ExecutionManager` at a real
ownership boundary: the manager owns executing work; this module owns
*recognising* a process as one of ours, which is the precondition for any
process-level control.

Two guards make this fail closed, and both matter because PIDs are recycled:

* the check is keyed to the live ``Popen`` object, not to a bare PID. Once the
  original runtime exits, a new process reusing that PID is simply not ours;
* when a start identity is supplied it must match Linux's process-start token.
  That catches the case where the PID is still ours *by number* but the
  process underneath was replaced.

Because of the first guard, this also keeps host-process control out of the
ordinary ``process`` capability: to act on a PID you must already own the
handle to it.
"""

from __future__ import annotations

from typing import Any

__all__ = ["owns_live_runtime_process"]


def owns_live_runtime_process(
    cancellation_registry: Any,
    *,
    task_id: str | None,
    pid: int,
    start_identity: str | None = None,
) -> bool:
    """Return whether *pid* is a currently live Athena runtime for *task_id*."""
    if not task_id or pid <= 0:
        return False
    from athena.execution.process_tree import process_start_identity

    current_identity = process_start_identity(pid)
    if current_identity is None:
        return False
    if start_identity is not None and current_identity != str(start_identity):
        return False

    def _live(runtime: Any, sid: Any) -> bool:
        owns = getattr(runtime, "owns_process", None)
        if callable(owns):
            return bool(owns(str(sid), pid, start_identity))
        return False

    for runtime, known_sid in cancellation_registry.task_sessions.get(task_id, ()):
        if _live(runtime, known_sid):
            return True
    for execution_id, (runtime, adopted_sid) in cancellation_registry.exec_runtimes.items():
        if cancellation_registry.executions.get(execution_id) != task_id or not adopted_sid:
            continue
        if _live(runtime, adopted_sid):
            return True
    return False
