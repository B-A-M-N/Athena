"""Reconcile the complex-coding work graph at completion.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the kernel decides when a task is complete; this module decides
whether the durable work graph honestly supports that completion.

The graph is normative for complex coding. A task must not reach COMPLETE
when mandatory milestones are not already VERIFIED. This module does not
synthesize milestone verification from objective-complete evidence: the
architecture, baseline, implementation, and verification milestones must be
proven at their proper chronological points, not retroactively narrated
after the task is done.

F2: returns a typed reconciliation result rather than logging. The caller
must transform COMPLETE to PARTIAL when required proof is missing, or to
RECOVERY_REQUIRED when durable identity/revision state is uncertain.
Failure and cancellation statuses remain untouched.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from athena.protocol.tasks import TaskStatus

__all__ = ["WorkGraphReconciliation", "reconcile_work_graph_on_complete", "verify_work_graph_on_complete"]


@dataclass(frozen=True)
class WorkGraphReconciliation:
    """Typed completion reconciliation result for the work graph."""

    status: TaskStatus
    unresolved_milestones: tuple[str, ...] = ()
    reason: str = ""

    @property
    def is_complete(self) -> bool:
        return self.status is TaskStatus.COMPLETE


async def reconcile_work_graph_on_complete(
    task: Any,
    state: Any,
    status: Any,
) -> WorkGraphReconciliation:
    """Return the honest terminal status the work graph actually supports."""
    graph = getattr(state, "work_graph", None)
    if graph is None or status is not TaskStatus.COMPLETE:
        return WorkGraphReconciliation(status=status)
    mandatory = [
        node
        for node in graph.nodes.values()
        if node.kind == "milestone" and node.status != "VERIFIED"
    ]
    if mandatory:
        return WorkGraphReconciliation(
            status=TaskStatus.PARTIAL,
            unresolved_milestones=tuple(n.node_id for n in mandatory),
            reason="unverified mandatory work-graph milestones",
        )
    return WorkGraphReconciliation(status=TaskStatus.COMPLETE)


async def verify_work_graph_on_complete(
    kernel: Any,
    task: Any,
    state: Any,
    status: Any,
) -> None:
    """Compatibility wrapper: reconcile without changing status (legacy callers)."""
    # Kept for backward compatibility with existing kernel wiring.  New
    # code should call reconcile_work_graph_on_complete and handle the
    # typed result.  This wrapper does not downgrade COMPLETE; the caller
    # must use the typed result for that.
