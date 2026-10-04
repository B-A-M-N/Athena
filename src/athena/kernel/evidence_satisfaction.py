"""Deciding whether accumulated work evidence satisfies a task.

Split out of :mod:`athena.kernel.termination` at a real ownership boundary:
the evaluator decides *when the loop stops*; these predicates decide whether
what was observed actually proves what was asked.

Two precedence rules carry the weight:

* **Typed obligations outrank strategy hints.** A task whose execution plan
  carries an evidence obligation is judged against that obligation, full stop.
  A strategy-classification mistake cannot nullify a nonempty proof contract --
  otherwise a misclassified task could quietly complete with no proof.
* **The expected work kind must be matched, not merely any evidence.** A
  mutation objective requires an evidence item that is both ``MUTATION`` *and*
  carries a ``mutation_ref``; an external action needs an ``external_receipt``.
  Accepting any evidence would let an observation satisfy a mutation request.

Per-criterion research evidence fails closed too: a bundle with no requirement
ids only satisfies a criterion when it is the *only* required research
evidence, because otherwise it cannot be confidently matched to the right
criterion.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from athena.evidence import WorkEvidence
from athena.protocol.tasks import Criterion, TaskSpec
from athena.strategy import (
    EXECUTION,
    EXTERNAL_ACTION,
    MUTATION,
    OBSERVATION,
    resolve_turn_intent,
)
from athena.strategy_constants import OBSERVABLE_WORK_REQUIRED

__all__ = [
    "criterion_research_evidence_satisfied",
    "work_evidence_satisfies",
]

def work_evidence_satisfies(
    evidence: Sequence[WorkEvidence],
    *,
    task: TaskSpec,
    completion_mode: str,
) -> bool:
    """Whether ``evidence`` proves what this task asked to be done."""
    # Typed obligations outrank strategy hints.  A strategy-classification
    # mistake cannot nullify a nonempty proof contract.
    plan = getattr(task, "execution_plan", None)
    obligation = getattr(plan, "evidence_obligation", None) if plan is not None else None
    if obligation is not None and obligation.requires_evidence:
        return obligation.satisfied_by(evidence)
    if completion_mode != OBSERVABLE_WORK_REQUIRED:
        return True
    expected = resolve_turn_intent(task.objective).kind
    if expected == MUTATION:
        return any(item.kind == MUTATION and item.mutation_ref for item in evidence)
    if expected == EXTERNAL_ACTION:
        return any(item.kind == EXTERNAL_ACTION and item.external_receipt for item in evidence)
    if expected == EXECUTION:
        return any(item.kind == EXECUTION for item in evidence)
    if expected == OBSERVATION:
        return any(item.kind in {OBSERVATION, "artifact"} for item in evidence)
    return bool(evidence)


def criterion_research_evidence_satisfied(
    criterion: Criterion,
    evidence: Sequence[Any],
    *,
    total_required: int,
) -> bool:
    """Whether a research bundle satisfies this specific criterion."""
    requirement_id = str(criterion.evidence_requirement_id or criterion.id)
    for item in evidence:
        if not item.research_ready:
            continue
        if requirement_id in item.research_requirement_ids:
            return True
        # Legacy single-bundle criterion has no requirement id; fail closed
        # when multiple evidence criteria could cross-confuse.
        if total_required == 1 and not item.research_requirement_ids:
            return True
    return False
