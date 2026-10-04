"""Inference quality-floor policy for the broker.

This module owns the bounded escalation rules used by :class:`InferenceBroker`
when it selects a model.  It does not decide whether inference happens: the
kernel remains the sole action authority.  Keeping this logic out of
``kernel.py`` removes the broker's circular dependency on the kernel module
for policy constants.
"""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from athena.protocol.context import SubstantiveStrain
from athena.protocol.models import ModelQualityTier
from athena.protocol.tasks import ModelPolicy

if TYPE_CHECKING:
    from athena.kernel.kernel import RunState

__all__ = [
    "ESCALATION_STEP",
    "FALLBACK_ATTEMPTS",
    "QUALITY_ESCALATION_THRESHOLD",
    "escalation_reason",
    "escalation_note",
    "escalated_quality_floor",
    "is_quality_floor_escalated",
]


FALLBACK_ATTEMPTS = 8


def escalation_reason(state: "RunState | None") -> str:
    """Why this run's quality floor was raised.

    Substantive execution strain (repeated real failures) is a stronger
    signal than tool-input correction strain, and the distinction is what an
    operator reads to judge whether escalation was warranted.
    """
    strain = getattr(state, "substantive_strain", None)
    score = int(getattr(strain, "score", 0) or 0)
    return "substantive_execution_strain" if score > 0 else "tool_correction_strain"


def escalation_note(
    *,
    policy: ModelPolicy,
    escalated: ModelPolicy,
    state: "RunState | None",
    selection: Any = None,
) -> dict[str, Any]:
    """The durable escalation record attached to the run state.

    Recorded once per run so the reason a stronger model was chosen survives
    restart and remains inspectable after the fact.
    """
    strain = getattr(state, "substantive_strain", None)
    reason = escalation_reason(state)
    note: dict[str, Any] = {
        "reason": reason,
        "from_floor": getattr(policy, "min_quality_tier", None),
        "to_floor": getattr(escalated, "min_quality_tier", None),
    }
    if selection is not None:
        note["provider"] = selection.provider
        note["model"] = selection.model
    if strain is not None:
        preferred = getattr(strain, "preferred_correction", None)
        if callable(preferred):
            note["preferred_correction"] = preferred()
    return note


#: Tool-input corrections tolerated before the quality floor escalates one
#: tier.  Repeated malformed calls are a model-capability signal, not a
#: prompt problem.
QUALITY_ESCALATION_THRESHOLD = 2

#: Escalation is one tier per threshold crossing, capped at FRONTIER (the
#: ladder's top).  Escalated floors never retreat within the run: a run that
#: needed a stronger model keeps it.
ESCALATION_STEP = 1


def is_quality_floor_escalated(
    policy: ModelPolicy,
    escalated: ModelPolicy,
) -> bool:
    """Return whether ``escalated`` narrowed the floor relative to ``policy``.

    Comparison is semantic on ``min_quality_tier`` rank.  Identity is not a
    sufficient signal: ``replace`` on a frozen dataclass happens to return a
    new object, but tests and future callers should not depend on that.
    """
    base = getattr(policy, "min_quality_tier", None)
    raised = getattr(escalated, "min_quality_tier", None)
    if base is None:
        return raised is not None
    if raised is None:
        return False
    try:
        return ModelQualityTier(raised).rank > ModelQualityTier(base).rank
    except ValueError:
        # Invalid declarations are ignored by the escalation policy; an
        # invalid floor is never treated as an escalation.
        return False


def escalated_quality_floor(
    policy: ModelPolicy,
    state: RunState | None,
) -> ModelPolicy:
    """Raise the policy's quality floor when the run shows correction strain.

    Escalation only ever NARROWS the candidate set one declared tier at a
    time, and only when at least one registered model could be affected —
    with no tier declarations anywhere, this is a no-op and routing is
    unchanged.  The task policy object is never mutated (frozen dataclass).
    """
    base = getattr(policy, "min_quality_tier", None)
    total_corrections = 0
    substantive_score = 0
    if state is not None:
        counts = getattr(state, "tool_correction_counts", None)
        if isinstance(counts, dict):
            total_corrections = sum(int(v) for v in counts.values())
        strain = getattr(state, "substantive_strain", None)
        if isinstance(strain, SubstantiveStrain):
            substantive_score = strain.score
    if (
        total_corrections < QUALITY_ESCALATION_THRESHOLD
        and substantive_score < QUALITY_ESCALATION_THRESHOLD
    ):
        return policy
    steps = min(
        max(
            total_corrections // QUALITY_ESCALATION_THRESHOLD,
            substantive_score // QUALITY_ESCALATION_THRESHOLD,
        ),
        2,
    )
    try:
        current = (
            ModelQualityTier(str(base))
            if base
            else ModelQualityTier.ECONOMY  # undeclared base: escalate from the bottom
        )
    except ValueError:
        current = ModelQualityTier.ECONOMY
    rank = min(current.rank + steps * ESCALATION_STEP, ModelQualityTier.FRONTIER.rank)
    if rank <= current.rank:
        return policy  # base already at (or above) the escalation ceiling
    for tier in ModelQualityTier:
        if tier.rank == rank:
            return replace(policy, min_quality_tier=tier.value)
    return policy
