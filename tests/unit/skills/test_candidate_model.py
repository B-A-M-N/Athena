"""Candidate identity derived from immutable draft content.

Split from `athena.skills.models` into `athena.skills.candidate_model`.
The identifier is *derived*, not assigned, so the durable lifecycle can
upsert the same proposal after a retry or restart without a second mutable
identity authority.
"""

from __future__ import annotations

from athena.skills.candidate_model import SkillCandidate
from athena.skills.models import Skill


def _draft(**overrides):
    base = {
        "id": "skill-1",
        "name": "fix-the-thing",
        "description": "repair",
        "body": "1. read\n2. patch\n3. verify",
    }
    base.update(overrides)
    return Skill(**base)


def _candidate(**overrides):
    base = {"draft": _draft(), "source_task_id": "task-1", "target_skill": None}
    base.update(overrides)
    return SkillCandidate(**base)


class TestCandidateIdentity:
    def test_identifier_is_stable_for_identical_content(self):
        assert _candidate().id == _candidate().id

    def test_identifier_is_content_derived(self):
        assert _candidate().id.startswith("skill_candidate_")

    def test_a_different_source_task_yields_a_different_id(self):
        assert _candidate(source_task_id="task-2").id != _candidate().id

    def test_a_changed_body_yields_a_different_id(self):
        changed = _candidate(draft=_draft(body="1. read\n2. verify"))
        assert changed.id != _candidate().id

    def test_a_changed_name_yields_a_different_id(self):
        assert _candidate(draft=_draft(name="other")).id != _candidate().id

    def test_a_changed_version_yields_a_different_id(self):
        assert _candidate(draft=_draft(version=2)).id != _candidate().id

    def test_metadata_changes_do_not_change_identity(self):
        """Only instruction content identifies a draft; metadata is not
        authoritative instruction content."""
        base = _candidate()
        annotated = _candidate(draft=_draft(metadata={"note": "reviewed"}))
        assert base.id == annotated.id


class TestCandidateFields:
    def test_propose_name_comes_from_the_draft(self):
        assert _candidate().propose_name == "fix-the-thing"

    def test_defaults_are_conservative(self):
        candidate = _candidate()
        assert candidate.confidence == 0.0
        assert candidate.promotion_hint is True
        assert candidate.target_skill_version is None
        assert candidate.evidence == ()
