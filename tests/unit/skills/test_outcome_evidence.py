"""Outcome classification and the reliability signal it feeds.

Extracted from `SkillLifecycle.record_outcome` into
`athena.skills.outcome_evidence`.  The distinctions here decide which skills
are ranked higher later, so each is pinned directly:

* cancellation must never be recorded as a pass or a failure;
* verification is separate from passing;
* reliability is smoothed and bounded, and cannot be inflated by one
  observation or by cancellations.
"""

from __future__ import annotations

from athena.skills.outcome_evidence import (
    MAX_OUTCOME_HISTORY,
    accumulate_outcome,
    classify_outcome,
    reliability_score,
)


class TestClassifyOutcome:
    def test_cancelled_is_neither_pass_nor_failure(self):
        result = classify_outcome(True, {"status": "CANCELLED"})
        assert result.cancelled is True
        assert result.passed is None
        assert result.outcome_kind == "cancelled"

    def test_cancellation_is_case_insensitive(self):
        assert classify_outcome(False, {"status": "cancelled"}).cancelled is True

    def test_verified_pass(self):
        result = classify_outcome(True, None)
        assert result.outcome_kind == "verification_passed"
        assert result.evidence_key == "verified_reuses"
        assert result.verified is True

    def test_passed_but_unverified_is_not_a_verified_reuse(self):
        """A run that succeeded without proof is not a verified reuse."""
        result = classify_outcome(True, {"status": "COMPLETE", "verified": False})
        assert result.outcome_kind == "verification_failed"
        assert result.evidence_key == "failed_reuses"

    def test_explicit_failure_flag_is_honored(self):
        assert classify_outcome(False, None).outcome_kind == "verification_failed"


class TestReliabilityScore:
    def test_no_observations_is_neutral_zero(self):
        assert reliability_score({}) == 0.0

    def test_single_pass_is_smoothed_below_certainty(self):
        """Laplace smoothing: one success must not read as 1.0."""
        score = reliability_score({"verified_reuses": 1})
        assert 0.0 < score < 1.0

    def test_more_failures_lower_the_score(self):
        clean = reliability_score({"verified_reuses": 5, "failed_reuses": 0})
        mixed = reliability_score({"verified_reuses": 5, "failed_reuses": 5})
        assert mixed < clean

    def test_cancellations_do_not_move_the_score(self):
        base = reliability_score({"verified_reuses": 3, "failed_reuses": 1})
        with_cancel = reliability_score(
            {"verified_reuses": 3, "failed_reuses": 1, "cancelled_reuses": 99}
        )
        assert base == with_cancel

    def test_score_is_bounded(self):
        for evidence in (
            {"verified_reuses": 0, "failed_reuses": 10_000},
            {"verified_reuses": 10_000, "failed_reuses": 0},
        ):
            assert 0.0 <= reliability_score(evidence) <= 1.0


class TestAccumulateOutcome:
    def test_counts_the_matching_evidence_bucket(self):
        evidence = accumulate_outcome(
            {}, classify_outcome(True, None), version=1, task_id="t1", failure=None
        )
        assert evidence["verified_reuses"] == 1

    def test_cancellation_counts_its_own_bucket(self):
        evidence = accumulate_outcome(
            {},
            classify_outcome(True, {"status": "CANCELLED"}),
            version=1,
            task_id="t1",
            failure=None,
        )
        assert evidence["cancelled_reuses"] == 1
        assert evidence.get("verified_reuses") is None

    def test_failure_marks_refinement_required(self):
        evidence = accumulate_outcome(
            {}, classify_outcome(False, None), version=1, task_id="t1", failure=None
        )
        assert evidence["refinement_required"] is True

    def test_history_is_bounded(self):
        evidence: dict = {}
        for index in range(MAX_OUTCOME_HISTORY + 10):
            evidence = accumulate_outcome(
                evidence,
                classify_outcome(True, None),
                version=1,
                task_id=f"t{index}",
                failure=None,
            )
        assert len(evidence["outcomes"]) == MAX_OUTCOME_HISTORY
        # The retained window keeps the most recent entries.
        assert evidence["outcomes"][-1]["task_id"] == f"t{MAX_OUTCOME_HISTORY + 9}"

    def test_recorded_history_preserves_cancellation(self):
        evidence = accumulate_outcome(
            {},
            classify_outcome(True, {"status": "CANCELLED"}),
            version=3,
            task_id="t9",
            failure=None,
        )
        entry = evidence["outcomes"][-1]
        assert entry["cancelled"] is True
        assert entry["passed"] is None
        assert entry["version"] == 3
