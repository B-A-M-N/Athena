"""Selection-opportunity recording.

Extracted from `SkillSelector.select_with_evidence` into
`athena.skills.opportunities`.  The contract pinned here: **every applicable
skill is recorded, including ones below the selection limit.**  Persisting
only the selected skills would make "eligible but not selected"
indistinguishable from "never applicable", so later reuse evidence could not
tell whether a skill was rejected on relevance or simply never seen.
"""

from __future__ import annotations

from athena.skills.opportunities import (
    BELOW_THRESHOLD,
    ELIGIBLE,
    mark_selected,
    record_opportunity,
)


class _Skill:
    def __init__(self, skill_id="s1", version=1):
        self.id = skill_id
        self.version = version


def _record(skill, *, score, eligible):
    return record_opportunity(
        skill,
        score=score,
        eligible=eligible,
        task_class="debugging",
        environment="env_1",
        evidence=lambda: (f"score:{score:.6f}",),
    )


class TestRecordOpportunity:
    def test_an_opportunity_is_never_pre_selected(self):
        """Recording happens before selection, so `selected` starts false."""
        assert _record(_Skill(), score=9.0, eligible=True).selected is False

    def test_the_reason_distinguishes_eligible_from_below_threshold(self):
        assert _record(_Skill(), score=9.0, eligible=True).reason == ELIGIBLE
        assert _record(_Skill(), score=0.1, eligible=False).reason == BELOW_THRESHOLD

    def test_the_record_carries_task_and_environment(self):
        record = _record(_Skill(), score=1.0, eligible=True)
        assert record.task_class == "debugging"
        assert record.environment_fingerprint == "env_1"

    def test_the_score_and_evidence_are_recorded(self):
        record = _record(_Skill(), score=2.5, eligible=True)
        assert record.score == 2.5
        assert "score:2.500000" in record.evidence


class TestMarkSelected:
    def test_only_chosen_skills_are_marked(self):
        records = [
            _record(_Skill("a"), score=1.0, eligible=True),
            _record(_Skill("b"), score=2.0, eligible=True),
        ]
        marked = mark_selected(records, [_Skill("b")])
        assert [(r.skill_id, r.selected) for r in marked] == [("a", False), ("b", True)]

    def test_nothing_selected_marks_nothing(self):
        records = [_record(_Skill("a"), score=1.0, eligible=True)]
        assert mark_selected(records, [])[0].selected is False

    def test_revision_is_part_of_the_identity(self):
        """Two revisions of one skill are distinct opportunities."""
        records = [
            _record(_Skill("a", 1), score=1.0, eligible=True),
            _record(_Skill("a", 2), score=1.0, eligible=True),
        ]
        marked = mark_selected(records, [_Skill("a", 2)])
        assert [r.selected for r in marked] == [False, True]

    def test_every_record_survives_marking(self):
        records = [_record(_Skill(f"s{i}"), score=1.0, eligible=True) for i in range(4)]
        assert len(mark_selected(records, records[:2] and [_Skill("s0")])) == 4

    def test_records_keep_their_original_fields(self):
        records = [_record(_Skill("a"), score=1.5, eligible=True)]
        assert mark_selected(records, [_Skill("a")])[0].score == 1.5
