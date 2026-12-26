from __future__ import annotations

import asyncio
import inspect
import json
import logging
import sqlite3
from dataclasses import dataclass
from typing import Any

from athena.protocol.errors import (
    IllegalStateTransition,
    RequestCancelled,
    TaskBudgetExceeded,
    TaskDeadlineExceeded,
    TaskError,
)
from athena.protocol.failure import FailureInfo
from athena.protocol.messages import utcnow
from athena.protocol.task_codec import decode_task_spec
from athena.protocol.admission_identity import (
    TaskIdentityConflict,
    admission_fingerprint,
    admission_fingerprint_v1,
    parse_stored_fingerprint,
)
from athena.protocol.tasks import (
    Durability,
    TaskSpec,
    TaskStatus,
    TERMINAL_STATUSES,
)
from athena.state.events import EventStore
from athena.state.sessions import SessionRepository
from athena.state.tasks import TaskStore
from athena.state.task_finalizations import (
    TaskFinalizationStore,
)
from athena.tasks.manager_finalization import TaskFinalizationMixin
from athena.tasks.manager_events import (
    _child_lifecycle_payload,
    _event_type,
    _lifecycle_event_id,
)
from athena.tasks.result_decoding import (
    autonomy_value,
)

_logger = logging.getLogger("athena.tasks")

__all__ = [
    "TaskManager",
    "Task",
    "Decision",
    "TaskNotRunnable",
    "RequestCancelled",
]

Task = TaskSpec


def _deserialize(row: dict[str, Any]) -> TaskSpec:
    return decode_task_spec(row, status=row.get("status"))


@dataclass(frozen=True)
class Decision:
    """Literal stand-in for a termination decision (BUILDSPEC §18 finalize).

    The kernel's ``TerminationDecision`` is structurally interchangeable with
    this when feeding :meth:`TaskManager.finalize`.
    """

    terminal: bool = True
    reason: str = ""
    status: TaskStatus | None = None
    unresolved: tuple[str, ...] = ()
    summary: str = ""


class TaskNotRunnable(TaskError):
    code = "task_not_runnable"

    def __init__(self, task_id: str, status: TaskStatus, message: str = "") -> None:
        super().__init__(message or f"task {task_id} not runnable (status={status.value})")
        self.task_id = task_id
        self.status = status


class TaskManager(TaskFinalizationMixin):
    """Canonical task lifecycle owner (BUILDSPEC §15, §17-18).

    The manager is the single authority for task creation, status transitions,
    runnability, budget rollup, and result persistence. It never reasons or
    executes; it validates against the store-enforced table, persists, and
    emits events (BHV-014..024).
    """

    def __init__(
        self,
        *,
        task_store: TaskStore,
        events: EventStore | None = None,
        sessions: SessionRepository | None = None,
        budgets: Any = None,
        cancellations: Any = None,
        readiness_guard: Any = None,
        principal_id: str | None = None,
        finalizations: TaskFinalizationStore | None = None,
        steering_store: Any = None,
    ) -> None:
        self._store = task_store
        self._events = events
        self._sessions = sessions
        self._budgets = budgets
        self._model_response_store: Any = None
        self._cancellations = cancellations
        self._readiness_guard = readiness_guard
        self._principal_id = principal_id
        self._finalizations = finalizations
        self._steering_store = steering_store
        self._running_emitted: set[str] = set()
        # Optional post-finalization observers (knowledge pipeline). Each is an
        # async callable ``(task, result)`` invoked AFTER the terminal state is
        # durable; observer failures never affect the finalized result.
        self._finalize_observers: list[Any] = []
        # ``finalize_with_result`` makes the task terminal before observers
        # run. Keep a small per-task barrier so waiters do not return during
        # that visibility window and fork/cross-interface snapshots remain
        # stable.
        self._finalization_events: dict[str, asyncio.Event] = {}
        self._finalization_barrier: Any = None
        self._wakeup_callback: Any = None
        self._terminal_failures: dict[str, FailureInfo] = {}

    def add_finalize_observer(self, observer: Any) -> None:
        """Register an async ``(task, result)`` post-finalization hook."""
        self._finalize_observers.append(observer)

    def set_budget_tracker(self, budgets: Any) -> None:
        """Late-bind the budget authority (construction-order tolerant, §19)."""
        self._budgets = budgets

    def set_model_response_store(self, store: Any) -> None:
        """Bind durable provider-outcome liability checks."""
        self._model_response_store = store

    async def _release_model_reservations_if_safe(self, task_id: str) -> None:
        """Release only reservations whose provider outcome is known.

        An UNKNOWN provider outcome is an external liability, not an ordinary
        failed call. Keep its reservation across task finalization and restart
        until an operator reconciles the attempt.
        """
        store = self._model_response_store
        if store is not None:
            unresolved = getattr(store, "has_unresolved_liability", None)
            if callable(unresolved) and await unresolved(task_id):
                return
        release = getattr(self._budgets, "release_model_cost", None)
        if release is not None:
            await release(task_id)

    def set_cancellation_manager(self, cancellations: Any) -> None:
        """Late-bind the cancellation authority (construction-order tolerant, §20)."""
        self._cancellations = cancellations

    def set_readiness_guard(self, readiness_guard: Any) -> None:
        """Late-bind the service-owned readiness predicate.

        This is a validation guard, not the transforming admission authority.
        Service intake (TaskIntake / TaskAPI.submit / service.admit_task_spec)
        owns semantic normalization; TaskManager persists what it receives.
        """
        self._readiness_guard = readiness_guard

    def set_wakeup_callback(self, callback: Any) -> None:
        """Bind the local worker wakeup without making it task authority."""
        self._wakeup_callback = callback

    def set_finalization_barrier(self, callback: Any) -> None:
        """Bind the pre-publication resource quiescence authority."""
        self._finalization_barrier = callback

    @property
    def budgets(self) -> Any:
        return self._budgets

    @property
    def cancellations(self) -> Any:
        return self._cancellations

    # ------------------------------------------------------------------ #
    # Creation / intake (BHV-002, BHV-011..013)
    # ------------------------------------------------------------------ #
    async def validate_admission_identity(self, spec: TaskSpec) -> Task:
        """Validate an incoming task against the one durable admission identity.

        The persisted fingerprint is authoritative when present. A stale
        fingerprint from admission-identity v1 is accepted only under the
        explicit legacy rule: the full decoded contract and the durable
        autonomy label must also match. The stale identity itself is never
        rewritten as a side effect of admission.
        """
        row = await self._store.get(spec.id)
        if row is None:
            raise KeyError(f"Task not found: {spec.id}")
        current = _deserialize(row)
        stored_raw = str(row.get("admission_fingerprint") or "")
        stored_version, stored_digest = parse_stored_fingerprint(stored_raw)
        incoming = admission_fingerprint(spec)

        # No stored fingerprint: separate explicit legacy-compat path. The
        # current decoded spec must derive exactly the incoming fingerprint.
        if stored_version == 0 and not stored_digest:
            if admission_fingerprint(current) == incoming:
                return current
            raise TaskIdentityConflict(spec.id)

        # Corrupted or unrecognised fingerprint encoding: fail closed.
        if stored_version == 0:
            raise TaskIdentityConflict(spec.id)

        # v2 rows: the stored v2 fingerprint must match the incoming v2
        # fingerprint exactly. No legacy fallback can rescue a mismatch.
        if stored_version >= 2:
            if stored_digest == incoming.removeprefix("v2:"):
                return current
            raise TaskIdentityConflict(spec.id)

        # v1 rows: recompute the actual v1 projection from the decoded spec
        # and compare against the stored v1 digest. Autonomy must also agree
        # because v1 did not include it in the fingerprint payload.
        if stored_digest == admission_fingerprint_v1(current).removeprefix("v1:") and autonomy_value(current) == autonomy_value(spec):
            return current
        raise TaskIdentityConflict(spec.id)

    async def create(self, spec: TaskSpec) -> Task:
        # Readiness validation must precede session allocation and the durable
        # Task row. This is a GUARD, not the transforming admission authority:
        # every producer must first pass through service intake normalization,
        # then this store call persists the admitted spec. The callback is
        # deliberately not allowed to replace the spec.
        if self._readiness_guard is not None:
            result = self._readiness_guard(spec)
            if inspect.isawaitable(result):
                await result
        existing = await self._store.get(spec.id)
        if existing is not None:
            return await self.validate_admission_identity(spec)
        await self._ensure_session(spec)
        # AUTHORITY (Durability.AUTHORITY): the durable task row is the single
        # source of truth for the task's existence and state. It commits first
        # and is allowed to surface a real error (the task was NOT admitted).
        # Anything after it is BOOKKEEPING and must never roll back or mask
        # the authority commit (durability split, P1-27): a budget/cancellation
        # registration or event-emit failure cannot surface as a failed
        # ``create`` for a task that was actually admitted.
        try:
            await self._store.insert_task(
                spec.id,
                spec.session_id,
                spec.parent_task_id,
                spec.objective,
                admission_fingerprint=admission_fingerprint(spec),
                autonomy=autonomy_value(spec),
                acceptance_criteria=spec.acceptance_criteria,
                context_refs=spec.context_refs,
                workspace=spec.workspace,
                capability_policy=spec.capability_policy,
                model_policy=spec.model_policy,
                resource_budget=spec.resource_budget,
                deadline=spec.deadline,
                delivery=spec.delivery,
                execution_plan=spec.execution_plan,
                work_intent=spec.work_intent,
                metadata=dict(spec.metadata),
                status=TaskStatus.CREATED,
            )
        except sqlite3.IntegrityError:
            return await self.validate_admission_identity(spec)

        # ---- BOOKKEEPING (Durability.BOOKKEEPING), after the commit ------ #
        # Derived in-memory state (budget ledger, cancellation reset) and the
        # lifecycle event. Not authority: if one fails, the task still exists
        # and is runnable. Failures are logged and non-fatal, matching
        # ``_finalize_observers`` semantics.
        await self._bookkeeping(
            spec.id,
            Durability.BOOKKEEPING,
            "bookkeeping registration",
            self._register_bookkeeping,
            spec,
        )
        await self._bookkeeping(
            spec.id,
            Durability.BOOKKEEPING,
            "CREATED event emit",
            self._emit_created,
            spec,
        )
        return spec

    def _register_bookkeeping(self, spec: TaskSpec) -> None:
        """Register durable-adjacent bookkeeping for one newly created task."""
        if self._budgets is not None:
            self._budgets.register(spec)
        if self._cancellations is not None:
            self._cancellations.reset(spec.id)

    async def _emit_created(self, spec: TaskSpec) -> None:
        await self._emit(spec, TaskStatus.CREATED)

    async def _bookkeeping(self, task_id: str, durability: Durability, what: str, op, *args):
        """Run a deferred write under its declared Durability contract.

        The classification is what makes the split mechanical: a BOOKKEEPING
        failure is logged and swallowed (the authority row already committed);
        anything else — an AUTHORITY-classified write routed here by mistake,
        or a future Durability member — is re-raised, so the contract cannot
        silently erode.
        """
        try:
            result = op(*args)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:
            if durability is not Durability.BOOKKEEPING:
                raise
            _logger.warning(
                "task %s committed but %s failed (non-fatal): %s",
                task_id,
                what,
                exc,
            )

    async def _ensure_session(self, spec: TaskSpec) -> None:
        if self._sessions is None or not spec.session_id:
            return
        existing = await self._sessions.get(spec.session_id)
        if existing is None:
            parent_session_id = None
            if spec.parent_task_id:
                parent = await self._store.get(spec.parent_task_id)
                if parent is not None:
                    parent_session_id = parent.get("session_id")
            await self._sessions.create(
                spec.session_id,
                parent_id=parent_session_id,
                principal_id=self._principal_id,
                project_id=getattr(spec.workspace, "id", None),
            )

    async def enqueue(self, task_id: str) -> Task:
        await self.transition(task_id, TaskStatus.QUEUED)
        callback = self._wakeup_callback
        if callback is not None:
            try:
                outcome = callback()
                if asyncio.iscoroutine(outcome):
                    await outcome
            except Exception as exc:
                _logger.warning("worker wakeup failed after enqueue: %s", exc)
        return await self.get(task_id)

    async def get(self, task_id: str) -> Task:
        row = await self._store.get(task_id)
        if row is None:
            raise KeyError(f"Task not found: {task_id}")
        return _deserialize(row)

    async def list_by_status(self, status: TaskStatus) -> list[Task]:
        rows = await self._store.list_by_status(status) or []
        return [_deserialize(r) for r in rows]

    async def list_by_session(self, session_id: str) -> list[Task]:
        rows = await self._store.list_by_session(session_id) or []
        return [_deserialize(r) for r in rows]

    async def required_child_state(
        self, parent_task_id: str
    ) -> tuple[tuple[str, ...], tuple[str, ...]]:
        """Return (pending, failed) required direct children.

        Detached children have their own lifecycle and never hold the parent
        completion gate. A required child must reach COMPLETE, not merely a
        terminal status such as PARTIAL.
        """
        rows = await self._store.list_children(parent_task_id)
        pending: list[str] = []
        failed: list[str] = []
        for child in [_deserialize(row) for row in rows or []]:
            workspace = child.workspace
            if workspace is not None and (
                not workspace.required_child
                or str(workspace.delegate_mode or "").upper() == "DETACHED"
            ):
                continue
            status = TaskStatus((child.metadata or {}).get("status", TaskStatus.CREATED.value))
            if status is TaskStatus.COMPLETE:
                continue
            if status in TERMINAL_STATUSES:
                failed.append(f"child:{child.id}:{status.value}")
            else:
                pending.append(f"child:{child.id}:{status.value}")
        return tuple(pending), tuple(failed)

    # ------------------------------------------------------------------ #
    # Acquisition / runnability (§17-18: acquire -> assert_runnable)
    # ------------------------------------------------------------------ #
    async def get_runnable(self, task_id: str) -> Task:
        """Re-read a task that must already be RUNNING under a worker lease.

        Used by the kernel after the worker has established ownership. Raises
        :class:`TaskNotRunnable` for any non-RUNNING status so the kernel can
        never start driving unowned work.
        """
        task = await self.get(task_id)
        status = task.metadata.get("status") if isinstance(task.metadata, dict) else None
        if status != TaskStatus.RUNNING.value:
            raise TaskNotRunnable(task_id, TaskStatus(status) if status else TaskStatus.CREATED)
        return task

    async def acquire_for_test_only(self, task_id: str) -> Task:
        """Non-production acquisition WITHOUT ownership.

        Test/lifecycle compatibility only. Production execution must go
        through TaskWorker (which acquires with a lease) or
        ``acquire_with_ownership``. This method transitions CREATED/QUEUED/
        INTERRUPTED to RUNNING without establishing a lease, so it cannot
        fence effects or finalization. It exists so state-transition unit
        tests do not need a worker harness; architecture lint treats it as
        a test-only boundary.
        """
        row = await self._store.get(task_id)
        if row is None:
            raise KeyError(f"Task not found: {task_id}")
        status = TaskStatus(row["status"])
        if status == TaskStatus.CREATED:
            await self._store.transition(task_id, TaskStatus.QUEUED)
            await self._emit(_deserialize(row), TaskStatus.QUEUED)
            status = TaskStatus.QUEUED
        if status == TaskStatus.QUEUED:
            await self._store.transition(task_id, TaskStatus.RUNNING)
            await self._emit(_deserialize(row), TaskStatus.RUNNING)
        elif status == TaskStatus.RUNNING:
            if task_id not in self._running_emitted:
                await self._emit(_deserialize(row), TaskStatus.RUNNING)
            self._running_emitted.add(task_id)
        elif status == TaskStatus.INTERRUPTED:
            await self._store.transition(task_id, TaskStatus.RUNNING)
            await self._emit(_deserialize(row), TaskStatus.RUNNING)
        elif status in TERMINAL_STATUSES:
            raise IllegalStateTransition(
                f"task {task_id} cannot be acquired (status={status.value})"
            )
        return await self.get(task_id)

    async def claim_with_lease(
        self,
        statuses: tuple[TaskStatus, ...],
        *,
        worker_id: str,
        lease_duration_seconds: float,
        reclaim_grace_seconds: float,
    ) -> dict[str, Any] | None:
        """Claim the next available task with a durable lease and return the raw row."""
        return await self._store.claim_with_lease(
            statuses,
            worker_id=worker_id,
            lease_duration_seconds=lease_duration_seconds,
            reclaim_grace_seconds=reclaim_grace_seconds,
        )

    async def acquire_with_ownership(
        self,
        task_id: str,
        *,
        worker_id: str,
        lease_duration_seconds: float,
    ) -> Task:
        """Acquire a specific task with ownership, respecting an existing lease."""
        await self._store.acquire_with_ownership(
            task_id,
            worker_id=worker_id,
            lease_duration_seconds=lease_duration_seconds,
        )
        return await self.get(task_id)

    async def renew_lease(
        self,
        task_id: str,
        *,
        worker_id: str,
        lease_duration_seconds: float,
    ) -> bool:
        """Renew the lease on a claimed task."""
        return await self._store.renew_lease(
            task_id,
            worker_id=worker_id,
            lease_duration_seconds=lease_duration_seconds,
        )

    async def set_retry_count(self, task_id: str, count: int) -> None:
        """Set the retry count on a task."""
        await self._store.set_retry_count(task_id, count)

    async def ownership_snapshot(self, task_id: str) -> dict[str, Any] | None:
        """Return the raw ownership row for a task (status/claimed_by/lease)."""
        return await self._store.get(task_id)

    async def count_children(self, parent_task_id: str) -> int:
        """Count non-terminal child tasks for the delegation hierarchy."""
        return await self._store.count_children(parent_task_id)

    async def persist_runtime_recovery_hint(self, **kwargs: Any) -> None:
        """Persist a recovery hint on the task's durable record."""
        await self._store.persist_runtime_recovery_hint(**kwargs)

    async def assert_runnable(self, task: Task | str) -> Task:
        task_id = task.id if isinstance(task, TaskSpec) else str(task)
        row = await self._store.get(task_id)
        if row is None:
            raise KeyError(f"Task not found: {task_id}")
        status = TaskStatus(row["status"])
        if status == TaskStatus.CANCELLED:
            raise RequestCancelled(f"task {task_id} cancelled")
        if status != TaskStatus.RUNNING:
            raise TaskNotRunnable(task_id, status)
        spec = _deserialize(row)
        if spec.deadline is not None and utcnow() >= spec.deadline:
            raise TaskDeadlineExceeded(f"task {task_id} passed its deadline")
        if self._budgets is not None:
            exhausted = await self._budgets.exhausted(task_id)
            if exhausted:
                raise TaskBudgetExceeded(f"task {task_id} resource budget exhausted")
        if self._cancellations is not None and self._cancellations.is_cancelled(task_id):
            raise RequestCancelled(f"task {task_id} cancelled")
        return spec

    # ------------------------------------------------------------------ #
    # Transitions
    # ------------------------------------------------------------------ #
    async def transition(self, task_id: str, to: TaskStatus, *, reason: str = "") -> None:
        await self._store.transition(task_id, to)
        spec = await self.get(task_id)
        await self._emit(spec, to, reason=reason)

    # ------------------------------------------------------------------ #
    # Finalization (§18; §72 TaskResult)
    # ------------------------------------------------------------------ #
    async def _emit(
        self,
        task: Task,
        status: TaskStatus,
        *,
        reason: str = "",
        failure: FailureInfo | None = None,
    ) -> None:
        if self._events is None:
            return
        payload: dict[str, Any] = {"status": status.value}
        if reason:
            payload["reason"] = reason
        if failure is not None:
            payload["failure"] = failure.as_dict()
        causal = (task.metadata or {}).get("_causal")
        if isinstance(causal, dict) and causal.get("kind") == "pack_hook":
            # Only the durable TaskSpec metadata may establish hook lineage;
            # event payload fields are never consulted as authority.
            try:
                causal_depth = max(0, int(causal.get("depth", 0)))
            except (TypeError, ValueError):
                causal_depth = 0
            payload["_causal"] = {
                "kind": "pack_hook",
                "root_event_id": str(causal.get("root_event_id") or task.id),
                "hook_id": str(causal.get("hook_id") or ""),
                "depth": causal_depth,
            }
        causal_id = None
        if isinstance(causal, dict) and causal.get("kind") == "pack_hook":
            causal_id = "athena-pack-hook:" + json.dumps(
                payload["_causal"], sort_keys=True, separators=(",", ":")
            )
        mission_plan = (task.metadata or {}).get("_athena_mission_plan")
        if isinstance(mission_plan, dict) and mission_plan.get("phase"):
            # Self-host phase is durable mission state, not a renderer guess.
            # Repeating it on lifecycle events lets every projection recover
            # the operator-visible phase after a restart or replay.
            payload["self_host_phase"] = str(mission_plan["phase"])
        # Scheduler event triggers are durable observations. Preserve the
        # bounded trigger envelope on the task lifecycle event so the task's
        # world-state view can explain what caused this maintenance run.
        trigger_event = (task.metadata or {}).get("_trigger_event")
        if isinstance(trigger_event, dict):
            payload["trigger_event"] = dict(trigger_event)
        await self._events.append_event(
            _event_type(status),
            payload,
            task_id=task.id,
            session_id=task.session_id,
            causal_id=causal_id,
            id=_lifecycle_event_id(task, status, payload),
        )
        # Child lifecycle events are emitted on the parent's stream as well
        # as the child's own TaskCreated/TaskCompleted stream.  This keeps
        # delegation observable in production projections instead of relying
        # on test-only manufactured events.
        if task.parent_task_id and status == TaskStatus.CREATED:
            child_payload = _child_lifecycle_payload(task, status)
            await self._events.append_event(
                "ChildTaskCreated",
                child_payload,
                task_id=task.parent_task_id,
                session_id=task.session_id,
            )
        elif task.parent_task_id and status in TERMINAL_STATUSES:
            child_payload = _child_lifecycle_payload(task, status)
            await self._events.append_event(
                "ChildTaskCompleted",
                child_payload,
                task_id=task.parent_task_id,
                session_id=task.session_id,
            )
