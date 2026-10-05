"""Typed obligation projection for one task's required acceptance criteria.

Split out of :mod:`athena.verification.planner` at a real ownership boundary:
the planner selects probes; this module states which of the task's own
obligations remain unproven by them.

An obligation is "uncovered" when its evidence is not independent — the plan
generated the criterion itself, so the criterion cannot also be its proof.
That distinction is what stops a self-generated probe from satisfying the
requirement it was derived from.
"""

from __future__ import annotations

from typing import Any

from athena.protocol.tasks import Criterion
from athena.verification.proof_independence import criterion_independence as neutral_independence

__all__ = ["UNPROVEN", "criterion_independence", "project_objective_obligations"]

#: Independence label for a criterion whose evidence is not independent of
#: the plan that generated it.
UNPROVEN = "unproven"


def criterion_independence(criterion: Criterion) -> str:
    """Return the neutral proof-independence classification for one criterion."""
    return neutral_independence(criterion)


def project_objective_obligations(
    task: Any,
    impacted_tests: tuple[str, ...],
) -> tuple[tuple[dict[str, Any], ...], tuple[str, ...]]:
    """Project the task's required criteria into typed obligations.

    Returns the obligations and the ids of those still unproven.  Impacted
    tests are attached as *supporting project resources* — they explain why a
    probe was selected, and are never treated as the probe's proof.
    """
    obligations = tuple(
        {
            "obligation_id": criterion.id,
            "description": criterion.description,
            "required": bool(criterion.required),
            "proof_ids": [criterion.id],
            "independence": criterion_independence(criterion),
            "supporting_project_tests": list(impacted_tests),
        }
        for criterion in task.acceptance_criteria
        if criterion.required
    )
    uncovered = tuple(
        str(obligation["obligation_id"])
        for obligation in obligations
        if obligation["independence"] == UNPROVEN
    )
    return obligations, uncovered
