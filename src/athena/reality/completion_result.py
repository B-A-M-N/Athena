"""Typed outcome records for the two-phase Reality completion saga."""

from __future__ import annotations

from athena.kernel.work_graph_completion import WorkGraphReconciliation
from athena.protocol.tasks import TaskStatus
from athena.protocol.termination import TerminationDecision

__all__ = ["RealityCompletionResult"]


class RealityCompletionResult:
    """Outcome of preparing, reconciling, or committing a task's proof.

    ``decision`` is the terminal decision the kernel should finalize with.
    ``prepared_branch_id`` names the exact proven candidate when the caller
    has explicitly selected it for promotion; ``committed`` is True only after
    that promotion has been proven against reality.
    """

    def __init__(
        self,
        *,
        decision: TerminationDecision,
        committed: bool = False,
        branch_id: str | None = None,
        prepared_branch_id: str | None = None,
        certificate: dict | None = None,
        reconciliation: WorkGraphReconciliation | None = None,
        error: str | None = None,
    ) -> None:
        self.decision = decision
        self.committed = committed
        self.branch_id = branch_id
        self.prepared_branch_id = prepared_branch_id
        self.certificate = certificate
        self.reconciliation = reconciliation
        self.error = error

    @property
    def status(self) -> TaskStatus | None:
        return self.decision.status
