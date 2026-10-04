"""Outcome record for preparing a speculative task for finalization.

Split out of :mod:`athena.reality.coordinator` so the completion-preparation
owners can construct it without importing the coordinator that owns them.

``decision`` is the (possibly modified) termination decision the kernel should
finalize with.  ``committed`` is True when a candidate branch was promoted to
the real workspace during preparation.
"""

from __future__ import annotations


from athena.protocol.tasks import TaskStatus
from athena.protocol.termination import TerminationDecision

__all__ = ["RealityCompletionResult"]


class RealityCompletionResult:
    """Outcome of preparing a speculative task for finalization.

    ``decision`` is the (possibly modified) termination decision the kernel
    should finalize with.  ``committed`` is True when a candidate branch was
    promoted to the real workspace during preparation.
    """

    def __init__(
        self,
        *,
        decision: TerminationDecision,
        committed: bool = False,
        branch_id: str | None = None,
        certificate: dict | None = None,
        error: str | None = None,
    ) -> None:
        self.decision = decision
        self.committed = committed
        self.branch_id = branch_id
        self.certificate = certificate
        self.error = error

    @property
    def status(self) -> TaskStatus | None:
        return self.decision.status
