"""Recording every applicable skill as a selection opportunity.

Split out of :mod:`athena.skills.selector` at a real ownership boundary: the
selector decides which skills to *offer*; this module records what was
available and why.

The contract is that **every applicable skill is recorded, including ones
below the selection limit**.  Persisting only the selected skills would make
"eligible but not selected" indistinguishable from "never applicable", so
later reuse evidence could not tell whether a skill was rejected on
relevance or simply never seen.

Selection is therefore a second, explicit step that marks a subset of
already-recorded opportunities -- never a filter over what was recorded.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

__all__ = ["mark_selected", "record_opportunity"]

#: Reason recorded when an applicable skill scored below the bar.
BELOW_THRESHOLD = "applicable but below selection threshold"

#: Reason recorded when an applicable skill scored high enough to be offered.
ELIGIBLE = "deterministic applicability plus relevance score"


def record_opportunity(
    skill: Any,
    *,
    score: float,
    eligible: bool,
    task_class: str,
    environment: str,
    evidence: Callable[[], tuple[str, ...]],
) -> Any:
    """Build one selection-evidence record for an applicable skill."""
    from athena.skills.models import SkillSelectionRecord

    return SkillSelectionRecord(
        skill_id=skill.id,
        version=int(skill.version or 1),
        task_class=task_class,
        environment_fingerprint=environment,
        score=score,
        applicable=True,
        selected=False,
        reason=ELIGIBLE if eligible else BELOW_THRESHOLD,
        evidence=evidence(),
    )


def mark_selected(records: list[Any], selected: list[Any]) -> tuple[Any, ...]:
    """Mark the recorded opportunities whose skill was actually selected.

    Matching is by ``(skill_id, version)`` so the right revision of a skill is
    marked even when several revisions of the same id were applicable.
    """
    chosen = {(skill.id, int(skill.version or 1)) for skill in selected}
    return tuple(
        record.__class__(
            **{**record.__dict__, "selected": (record.skill_id, record.version) in chosen}
        )
        for record in records
    )
