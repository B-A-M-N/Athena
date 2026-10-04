"""Durable skill_evidence row construction.

Split from `SkillLifecycle` into `athena.skills.evidence_rows`.  The
contracts pinned here:

* **selection evidence is a qualification record, never authority** — it
  records applicability and selection only, and never a pass/fail verdict;
* a record that does not identify a skill revision is **skipped**, not
  persisted as noise;
* outcome rows are addressed by `(skill_id, version)` so an outcome always
  lands on the exact revision that was applied, and a cancelled run records
  `passed = NULL` rather than a coerced boolean.
"""

from __future__ import annotations

import json

from athena.skills.evidence_rows import outcome_row, selection_row, selection_rows


def _row(record, task_id="task-1"):
    """Selection row as the INSERT would bind it (id/timestamp excluded)."""
    return selection_row(record, task_id=task_id)


class TestSelectionRow:
    def test_row_records_eligibility_and_selection_only(self):
        row = _row({"skill_id": "s1", "selected": False, "applicable": True})
        payload = json.loads(row[12])
        assert payload["record_kind"] == "skill_selection"
        # No pass/fail verdict is recorded for a selection.
        assert row[8] is None  # passed
        assert row[9] is False  # cancelled
        assert row[10] is None  # verified

    def test_selected_and_eligible_are_distinct_outcomes(self):
        assert _row({"skill_id": "s1", "selected": True})[7] == "selected"
        assert _row({"skill_id": "s1", "selected": False})[7] == "eligible"

    def test_row_is_addressed_by_task_and_revision(self):
        row = _row({"skill_id": "s1", "version": 4}, task_id="task-9")
        assert row[1] == "s1"
        assert row[2] == 4
        assert row[3] == "task-9"

    def test_selection_payload_carries_no_transcript_or_arguments(self):
        payload = json.loads(_row({"skill_id": "s1", "evidence": ["why-a"]})[12])
        assert payload["evidence"] == ["why-a"]
        assert "arguments" not in payload
        assert "transcript" not in payload


class TestMalformedSelectionRecords:
    def test_a_record_without_a_skill_id_is_skipped(self):
        assert _row({}) is None
        assert _row({"skill_id": "   "}) is None

    def test_a_record_with_an_unparseable_version_is_skipped(self):
        assert _row({"skill_id": "s1", "version": "x"}) is None

    def test_a_missing_version_defaults_to_one(self):
        assert _row({"skill_id": "s1"})[2] == 1

    def test_selection_rows_skips_only_the_malformed_ones(self):
        rows = selection_rows(
            [{"skill_id": "a"}, {}, {"skill_id": "b"}, {"skill_id": "c", "version": "x"}],
            task_id="t",
        )
        assert len(rows) == 2


class TestOutcomeRow:
    def _row(self, **overrides):
        base = dict(
            skill_id="s1",
            version=2,
            task_id="t1",
            task_class="code",
            environment_fingerprint="env-1",
            outcome_kind="verification_passed",
            passed=True,
            cancelled=False,
            verified=True,
            materially_contributed=True,
            failure=None,
        )
        base.update(overrides)
        return outcome_row(**base)

    def test_row_is_kind_outcome(self):
        assert self._row()[6] == "outcome"

    def test_outcome_kind_is_carried_through(self):
        assert self._row(outcome_kind="verification_failed")[7] == "verification_failed"

    def test_a_cancelled_run_records_no_pass_verdict(self):
        row = self._row(outcome_kind="cancelled", passed=None, cancelled=True, verified=False)
        assert row[8] is None
        assert row[9] is True

    def test_failure_envelope_is_preserved(self):
        row = self._row(failure={"status": "APPLY_FAILED"})
        assert json.loads(row[12]) == {"failure": {"status": "APPLY_FAILED"}}

    def test_missing_task_class_defaults_to_unknown(self):
        assert self._row(task_class="")[4] == "unknown"

    def test_missing_environment_fingerprint_is_empty(self):
        assert self._row(environment_fingerprint="")[5] == ""
