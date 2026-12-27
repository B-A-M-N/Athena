"""Task lifecycle helpers for AgentKernel (BUILDSPEC §15, §16).

The kernel orchestrates iteration; it does not own SQL. This facade is a thin,
kernel-facing view over the canonical :class:`~athena.tasks.manager.TaskManager`,
which owns status validation, transition, event emission, and result
persistence. ``TaskLifecycle`` exists so ``AgentKernel`` keeps its existing
`acquire -> assert_runnable -> transition` interface while delegating the
authority to ``TaskManager``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from athena.protocol.tasks import (
    TaskSpec,
    TaskStatus,
)
from athena.state.tasks import TaskStore

from athena.tasks.manager import TaskManager
from athena.kernel.lifecycle_decode import deserialize_task

__all__ = ["TaskLifecycle", "deserialize_task"]


@dataclass
class TaskLifecycle:
    """Kernel-facing facade over the canonical :class:`TaskManager`.

    The ``manager`` is REQUIRED — there is exactly one TaskManager in the system
    (INV-002), created by AthenaService and injected here. This facade NEVER
    constructs its own manager (that was the duplicate-authority bug).
    """

    manager: TaskManager
    store: TaskStore | None = None
    events: Any = None
    _initialised: bool = False

    def __post_init__(self) -> None:
        if self.store is None:
            object.__setattr__(self, "store", getattr(self.manager, "_store", None))
        if self.events is None:
            object.__setattr__(self, "events", getattr(self.manager, "_events", None))
        object.__setattr__(self, "_initialised", True)

    async def acquire(self, task_id: str) -> TaskSpec:
        """Load the task for a worker that already owns the RUNNING lease.

        The kernel does not create its own execution ownership: the worker
        (or a targeted runner using ``acquire_with_ownership``) establishes
        the durable lease before calling the kernel. This only re-reads the
        durable row and refuses to transition a non-RUNNING task.
        """
        return await self.manager.get_runnable(task_id)

    async def assert_runnable(self, task: TaskSpec) -> None:
        """Re-check the persisted status; raise if the task is not RUNNING."""
        await self.manager.assert_runnable(task)

    async def transition(
        self,
        task_id: str,
        new_status: TaskStatus,
        *,
        session_id: str | None = None,
    ) -> None:
        await self.manager.transition(task_id, new_status)

    def set_budget_tracker(self, budgets: Any) -> None:
        """Forward a late-bound budget authority to the manager (§19)."""
        self.manager.set_budget_tracker(budgets)

    def set_cancellation_manager(self, cancellations: Any) -> None:
        """Forward a late-bound cancellation authority to the manager (§20)."""
        self.manager.set_cancellation_manager(cancellations)

    async def finalize(self, task, *args: Any, **kwargs: Any):
        """Delegate terminal finalization to TaskManager (§18, §86).

        Returns the persisted :class:`TaskResult`. The manager owns the
        atomic transition + result persistence and subsequent event emission.
        """
        return await self.manager.finalize(task, *args, **kwargs)
