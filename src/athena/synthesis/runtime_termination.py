"""Process-tree termination for a persistent generated runtime.

Split out of :class:`~athena.synthesis.runtime.PersistentGeneratedSession` at a
real ownership boundary: the session owns the child process and its lifetime;
this module owns the decision about when that process handle may be retired.

That decision is not simply "did it die". A process that exited before cleanup
cannot satisfy the stronger process-tree proof contract, but its session handle
must still be retired once no owned descendants remain -- otherwise a later
call could reuse a runtime that no longer exists. So the handle is released
when the process is **proven dead**, *or* when it was already dead and left no
survivors.

When it is not released, the conservative cleanup obligation stays with the
caller: the returned :class:`ProcessKillOutcome` is the authority on whether
anything owned is still running, and a caller that ignores that outcome is
accepting an unproven kill, not a clean close.
"""

from __future__ import annotations

from typing import Any

__all__ = ["release_process_handle", "terminate_generated_process"]


async def terminate_generated_process(
    process: Any,
    *,
    timeout: float,
    kill_tree: Any,
    outcome_type: Any,
) -> tuple[Any, bool]:
    """Kill the process tree and report ``(outcome, release_handle)``."""
    if process is None:
        return outcome_type(proven_dead=True, already_dead=True), True
    outcome = await kill_tree(process, timeout=timeout)
    release = bool(outcome.proven_dead or (outcome.already_dead and not outcome.survivors))
    return outcome, release


async def release_process_handle(session: Any, outcome: Any) -> None:
    """Retire the session's process handle and stop its stderr drain."""
    import asyncio

    if outcome.proven_dead or (outcome.already_dead and not outcome.survivors):
        session._process = None
    if outcome.proven_dead and session._stderr_task is not None:
        session._stderr_task.cancel()
        await asyncio.gather(session._stderr_task, return_exceptions=True)
        session._stderr_task = None
