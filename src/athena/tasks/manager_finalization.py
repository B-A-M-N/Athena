"""Task finalization and result persistence mechanics.

Split from :mod:`athena.tasks.manager` at the finalization boundary: the
manager owns lifecycle transitions; this mixin owns the atomic terminal
result write, post-commit observers, and reconciliation.
"""

from __future__ import annotations

import asyncio
import inspect
import logging
from typing import Any

from athena.protocol.failure import FailureInfo
from athena.protocol.messages import utcnow
from athena.protocol.tasks import (
    FINAL_STATUSES,
    TaskResult,
    TaskSpec,
    TaskStatus,
    UsageSummary,
)
from athena.state.task_finalizations import (
    COMMITTED,
    OBSERVER_DONE,
    OBSERVER_FAILED,
    OBSERVER_RUNNING,
    QUIESCING,
    RECOVERY_REQUIRED,
)
from athena.tasks.manager_events import (
    _art,
    _mut,
    _observer_key,
    _ref_kv,
)
from athena.tasks.result_decoding import budget_usage_payload, decode_result


_logger = logging.getLogger("athena.tasks")


Task = TaskSpec


class TaskFinalizationMixin:
    async def finalize(
        self,
        task: Task | str,
        response: Any = None,
        decision: Any | None = None,
        *,
        status: TaskStatus | None = None,
        reason: str | None = None,
        usage: UsageSummary | None = None,
        summary: str = "",
        unresolved: tuple | None = None,
        evidence: tuple = (),
        artifacts: tuple = (),
        mutations: tuple = (),
        failure: FailureInfo | None = None,
        _allow_recovery_completion: bool = False,
    ) -> TaskResult:
        task_id = task.id if isinstance(task, TaskSpec) else str(task)
        resolved = await self.get(task_id)

        if status is None:
            status = getattr(decision, "status", None) or TaskStatus.COMPLETE
        if not reason:
            reason = getattr(decision, "reason", "") or "task finalised"
        if not summary:
            summary = getattr(decision, "summary", "") or reason

        if usage is None:
            usage = UsageSummary()
        result_unresolved = (
            tuple(unresolved)
            if unresolved is not None
            else tuple(getattr(decision, "unresolved", ()) or ())
        )
        result = TaskResult(
            task_id=task_id,
            status=status,
            summary=summary,
            evidence=tuple(evidence or ()),
            artifacts=tuple(artifacts or ()),
            mutations=tuple(mutations or ()),
            unresolved=result_unresolved,
            usage=usage,
            created_at=utcnow(),
        )
        barrier = self._finalization_events.setdefault(task_id, asyncio.Event())

        # Write the complete intended result before attempting resource
        # quiescence. If the process dies in the barrier, recovery must have
        # the original terminal status and payload — not just a marker saying
        # that cleanup was uncertain.
        if self._finalizations is not None and status in FINAL_STATUSES:
            await self._finalizations.prepare(result)
            await self._finalizations.set_phase(task_id, QUIESCING)

        # Resource ownership is part of the completion claim. Do not publish
        # COMPLETE/PARTIAL/FAILED/CANCELLED while a task-owned process or
        # session still lacks a durable close proof. The barrier parks the
        # task in RECOVERY_REQUIRED, which is resumable and visible to the
        # operator, instead of manufacturing a terminal success.
        if self._finalization_barrier is not None:
            try:
                barrier_result = self._finalization_barrier(resolved, result)
                if inspect.isawaitable(barrier_result):
                    barrier_result = await barrier_result
            except Exception as exc:  # fail closed into recoverable state
                _logger.warning("task %s finalization barrier failed: %s", task_id, exc)
                barrier_result = {
                    "confirmed": False,
                    "unresolved": [{"resource_id": "unknown", "error": str(exc)}],
                    "failures": [{"error": str(exc)}],
                }
            if isinstance(barrier_result, dict) and not barrier_result.get("confirmed", False):
                unresolved = tuple(
                    str(
                        item.get("resource_id")
                        or item.get("resource_type")
                        or item.get("error")
                        or "resource"
                    )
                    if isinstance(item, dict)
                    else str(item)
                    for item in barrier_result.get("unresolved", ())
                )
                blocked_summary = (
                    "terminal result held: task-owned resource cleanup requires recovery"
                )
                blocked = TaskResult(
                    task_id=task_id,
                    status=TaskStatus.RECOVERY_REQUIRED,
                    summary=blocked_summary,
                    unresolved=unresolved or ("resource_cleanup",),
                    usage=usage,
                    created_at=utcnow(),
                )
                if self._finalizations is not None:
                    await self._finalizations.set_phase(
                        task_id,
                        RECOVERY_REQUIRED,
                        error=blocked_summary,
                    )
                marker_store = getattr(self._store, "record_recovery_marker", None)
                if marker_store is not None:
                    await marker_store(
                        task_id,
                        {
                            "kind": "task_finalization_quiescence",
                            "intended_status": status.value,
                            "summary": summary,
                            "failures": list(barrier_result.get("failures", ())),
                            "unresolved": list(barrier_result.get("unresolved", ())),
                            "recorded_at": utcnow().isoformat(),
                        },
                    )
                await self._finalize_atomically(task_id, TaskStatus.RECOVERY_REQUIRED, blocked)
                self._running_emitted.discard(task_id)
                await self._emit(
                    resolved,
                    TaskStatus.RECOVERY_REQUIRED,
                    reason=blocked_summary,
                )
                barrier.set()
                return blocked

        # Status + result MUST land atomically (§86): do the transition and the
        # result persistence inside a single DB transaction so a crash cannot
        # leave a terminal task with no result. Events are append-only side
        # effects emitted after commit.
        try:
            await self._finalize_atomically(
                task_id,
                status,
                result,
                allow_recovery_completion=_allow_recovery_completion,
                commit_pending=self._finalizations is not None,
            )
            await self._post_commit(resolved, result, failure=failure)
            return result
        finally:
            barrier.set()

    async def wait_for_finalization(self, task_id: str, *, timeout: float | None = None) -> None:
        """Wait for current-process post-finalization observers, if any.

        A terminal task loaded from a previous process has no in-memory barrier
        and is already safe to observe. This makes restart and API callers
        compatible while closing the in-process terminal/observer race.
        """
        barrier = self._finalization_events.get(task_id)
        if barrier is None or barrier.is_set():
            return
        if timeout is None:
            await barrier.wait()
        else:
            await asyncio.wait_for(barrier.wait(), timeout=max(float(timeout), 0.0))

    async def _finalize_atomically(
        self,
        task_id: str,
        status: TaskStatus,
        result: TaskResult,
        *,
        allow_recovery_completion: bool = False,
        recovery_finalization: bool = False,
        commit_pending: bool = False,
    ) -> None:
        usage = budget_usage_payload(result.usage)
        await self._store.finalize_with_result(
            task_id,
            status,
            result_status=result.status,
            summary=result.summary,
            evidence=[_ref_kv(e) for e in result.evidence],
            artifacts=[_art(e) for e in result.artifacts],
            mutations=[_mut(e) for e in result.mutations],
            unresolved=list(result.unresolved),
            usage=usage,
            allow_recovery_completion=allow_recovery_completion,
            recovery_finalization=recovery_finalization,
            commit_pending=commit_pending,
        )

    async def _post_commit(
        self,
        task: Task,
        result: TaskResult,
        *,
        failure: FailureInfo | None = None,
    ) -> None:
        """Publish a committed result and drain durable observers."""
        task_id = result.task_id
        if result.status in FINAL_STATUSES and self._steering_store is not None:
            try:
                await self._steering_store.mark_missed(task_id)
            except Exception as exc:
                _logger.warning("could not mark pending steering missed for %s: %s", task_id, exc)
        self._running_emitted.discard(task_id)
        if failure is not None:
            self._terminal_failures[task_id] = failure
        emitted_failure = self._terminal_failures.pop(task_id, None)
        await self._emit(task, result.status, failure=emitted_failure)

        if self._budgets is not None:
            await self._release_model_reservations_if_safe(task_id)
            self._budgets.consume_result(task_id, result.usage)
            persist_budget = getattr(self._budgets, "_persist_usage", None)
            if persist_budget is not None:
                await persist_budget(task_id)
        if self._cancellations is not None:
            self._cancellations.reset(task_id)

        pending = await self._finalizations.get(task_id) if self._finalizations else None
        observer_state = dict(pending.observer_state) if pending is not None else {}
        observer_failed = False
        for index, observer in enumerate(self._finalize_observers):
            key = _observer_key(observer, index)
            if observer_state.get(key) == OBSERVER_DONE:
                continue
            if self._finalizations is not None:
                await self._finalizations.set_observer_state(task_id, key, OBSERVER_RUNNING)
            current_observer_failed = False
            try:
                await observer(task, result)
            except Exception as exc:
                # Preserve failure isolation for the terminal task, but keep
                # the observer pending so a restart can replay the durable
                # bookkeeping/projection.  A process crash while RUNNING is
                # likewise retried on startup.
                current_observer_failed = True
                observer_failed = True
                _logger.warning(
                    "finalize observer %s failed for task %s: %s",
                    getattr(observer, "__name__", type(observer).__name__),
                    task_id,
                    exc,
                )
                if self._finalizations is not None:
                    await self._finalizations.set_observer_state(
                        task_id, key, OBSERVER_FAILED, error=str(exc)
                    )
            finally:
                if self._finalizations is not None and not current_observer_failed:
                    await self._finalizations.set_observer_state(task_id, key, OBSERVER_DONE)
        if self._finalizations is not None and not observer_failed:
            await self._finalizations.delete(task_id)

    async def commit_pending_finalization(self, task_id: str) -> TaskResult | None:
        """Commit the exact result retained by the finalization write-ahead."""
        if self._finalizations is None:
            return None
        pending = await self._finalizations.get(task_id)
        if pending is None:
            return None
        task = await self.get(task_id)
        raw = await self._store.get(task_id)
        current = TaskStatus(raw["status"]) if raw is not None else None
        if current in FINAL_STATUSES:
            await self._post_commit(task, pending.result)
            return pending.result
        if current is not TaskStatus.RECOVERY_REQUIRED:
            return None
        await self._finalize_atomically(
            task_id,
            pending.intended_status,
            pending.result,
            recovery_finalization=True,
            commit_pending=True,
        )
        await self._post_commit(task, pending.result)
        return pending.result

    async def reconcile_pending_finalizations(self, resource_finalizer: Any = None) -> int:
        """Recover pending terminal claims before workers are allowed to run."""
        if self._finalizations is None:
            return 0
        recovered = 0
        for pending in await self._finalizations.list_recoverable():
            raw = await self._store.get(pending.task_id)
            if raw is None:
                await self._finalizations.delete(pending.task_id)
                continue
            current = TaskStatus(raw["status"])
            if current in FINAL_STATUSES or pending.phase == COMMITTED:
                if pending.phase != COMMITTED:
                    await self._finalizations.set_phase(pending.task_id, COMMITTED)
                committed = await self.commit_pending_finalization(pending.task_id)
                if committed is not None and await self._finalizations.get(pending.task_id) is None:
                    recovered += 1
                continue
            if current is not TaskStatus.RECOVERY_REQUIRED:
                await self._store.transition(pending.task_id, TaskStatus.RECOVERY_REQUIRED)
                await self._emit(
                    await self.get(pending.task_id),
                    TaskStatus.RECOVERY_REQUIRED,
                    reason="pending terminal result requires resource recovery",
                )
            if resource_finalizer is None:
                continue
            task = await self.get(pending.task_id)
            await resource_finalizer.retry(task, pending.result)
            health = resource_finalizer.health()
            unresolved = getattr(resource_finalizer, "unresolved_for_task", None)
            task_unresolved = (
                unresolved(pending.task_id)
                if callable(unresolved)
                else [
                    item
                    for item in health.get("unresolved", ())
                    if item.get("task_id") == pending.task_id
                ]
            )
            if task_unresolved or health.get("durability_error"):
                continue
            committed = await self.commit_pending_finalization(pending.task_id)
            if committed is not None and await self._finalizations.get(pending.task_id) is None:
                recovered += 1
        return recovered

    async def get_result(self, task_id: str) -> TaskResult | None:
        row = await self._store.get(task_id)
        if row is None:
            return None
        return decode_result(row)

    async def apply_result(self, task_id: str, result: TaskResult) -> None:
        await self._persist_result(task_id, result)
        if self._budgets is not None:
            await self._release_model_reservations_if_safe(task_id)
            self._budgets.consume_result(task_id, result.usage)
            persist_budget = getattr(self._budgets, "_persist_usage", None)
            if persist_budget is not None:
                await persist_budget(task_id)

    # ------------------------------------------------------------------ #
    # Persistence / events
    # ------------------------------------------------------------------ #
    async def _persist_result(self, task_id: str, result: TaskResult) -> None:
        raw = await self._store.get(task_id)
        if raw is None:
            return
        usage = {
            "input_tokens": result.usage.input_tokens,
            "output_tokens": result.usage.output_tokens,
            "model_calls": result.usage.model_calls,
            "cost_usd": (str(result.usage.cost_usd) if result.usage.cost_known else None),
            "cost_known": result.usage.cost_known,
            "duration_ms": result.usage.duration_ms,
            "executions": result.usage.executions,
            "mutations": result.usage.mutations,
        }
        await self._store.persist_result(
            task_id,
            status=result.status,
            summary=result.summary,
            evidence=[_ref_kv(e) for e in result.evidence],
            artifacts=[_art(e) for e in result.artifacts],
            mutations=[_mut(e) for e in result.mutations],
            unresolved=list(result.unresolved),
            usage=usage,
        )
