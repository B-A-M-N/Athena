"""Validation-evidence checks behind the generated-capability verifier.

Extracted from `GeneratedCapabilityVerifier.review` into
`athena.synthesis.validation_cases`.  Every check is fail-closed, and the
invariants pinned here are the ones that decide whether a generated
capability may be promoted at all:

* declared totals must agree with the actual case records -- a self-reported
  `cases_passed` that disagrees with the cases is not evidence;
* a group with **no** cases is a failure, not a pass ("no negative input
  boundary is proven");
* effective effects may not widen the task-local sandbox ceiling;
* evidence that cannot be serialized cannot be promoted.
"""

from __future__ import annotations

from athena.synthesis.validation_cases import (
    SANDBOX_EFFECT_CEILING,
    check_derived_proof_corpus,
    check_negative_cases,
    check_positive_cases,
    check_sandbox_ceiling,
    check_serializable,
    count_passing,
    semantic_warning,
)


def _validation(**overrides):
    base = {
        "details": [{"passed": True}, {"passed": True}],
        "cases_total": 2,
        "cases_passed": 2,
        "negative_cases": [{"passed": True}],
        "negative_cases_total": 1,
        "negative_cases_passed": 1,
    }
    base.update(overrides)
    return base


class TestPositiveCases:
    def test_consistent_passing_cases_are_proven(self):
        assert check_positive_cases(_validation()) is None

    def test_no_cases_is_a_failure(self):
        assert check_positive_cases(_validation(details=[])) is not None

    def test_a_failed_case_is_not_proven(self):
        assert check_positive_cases(_validation(details=[{"passed": False}])) is not None

    def test_declared_total_must_match_the_case_list(self):
        assert check_positive_cases(_validation(cases_total=99)) is not None

    def test_declared_passed_count_must_match_the_cases(self):
        assert check_positive_cases(_validation(cases_passed=99)) is not None

    def test_non_list_details_is_a_failure(self):
        assert check_positive_cases(_validation(details="nope")) is not None


class TestNegativeCases:
    def test_consistent_negative_cases_are_proven(self):
        assert check_negative_cases(_validation()) is None

    def test_absent_negative_boundary_is_a_failure(self):
        assert check_negative_cases(_validation(negative_cases=[])) is not None

    def test_empty_boundary_fails_even_when_the_totals_agree(self):
        """Zero cases cannot prove a boundary, however the totals are declared."""
        assert (
            check_negative_cases(
                {"negative_cases": [], "negative_cases_total": 0, "negative_cases_passed": 0}
            )
            is not None
        )

    def test_empty_positive_cases_fail_even_when_the_totals_agree(self):
        assert (
            check_positive_cases({"details": [], "cases_total": 0, "cases_passed": 0}) is not None
        )

    def test_a_failed_negative_case_is_not_proven(self):
        assert check_negative_cases(_validation(negative_cases=[{"passed": False}])) is not None

    def test_declared_negative_total_must_match(self):
        assert check_negative_cases(_validation(negative_cases_total=42)) is not None


class TestDerivedProofCorpus:
    def test_absent_corpus_is_not_a_failure(self):
        assert check_derived_proof_corpus(_validation()) is None

    def test_malformed_corpus_is_ignored(self):
        assert check_derived_proof_corpus(_validation(derived_proof_corpus="x")) is None

    def test_all_passing_cases_are_accepted(self):
        assert (
            check_derived_proof_corpus(
                _validation(derived_proof_corpus={"cases": [{"analyzer_status": "ok"}]})
            )
            is None
        )

    def test_a_failed_derived_case_is_reported(self):
        assert (
            check_derived_proof_corpus(
                _validation(
                    derived_proof_corpus={
                        "cases": [{"analyzer_status": "ok"}, {"analyzer_status": "failed"}]
                    }
                )
            )
            == "a derived proof case failed behavioral execution"
        )


class TestSandboxCeiling:
    def test_read_and_execute_are_inside_the_ceiling(self):
        assert check_sandbox_ceiling(["READ_LOCAL"]) is None
        assert check_sandbox_ceiling(["EXECUTE", "READ_LOCAL"]) is None

    def test_a_wider_effect_is_refused(self):
        assert check_sandbox_ceiling(["WRITE_LOCAL"]) is not None
        assert check_sandbox_ceiling(["NETWORK"]) is not None

    def test_ceiling_is_exactly_read_local_and_execute(self):
        assert SANDBOX_EFFECT_CEILING == {"READ_LOCAL", "EXECUTE"}

    def test_no_effects_is_within_the_ceiling(self):
        assert check_sandbox_ceiling([]) is None


class TestSerializability:
    class _Unserializable:
        """`default=str` stringifies ordinary objects; only a cycle fails."""

        validation = {}

        @property
        def effective_effects(self):
            return []

        def to_record(self):
            record: dict = {}
            record["self"] = record
            return record

    def test_unserializable_evidence_is_refused(self):
        reason = check_serializable(self._Unserializable())
        assert reason is not None and "not serializable" in reason

    def test_serializable_evidence_passes(self):
        class _Ok:
            def to_record(self):
                return {"a": 1}

        assert check_serializable(_Ok()) is None


class TestCounting:
    def test_only_records_reporting_passed_are_counted(self):
        assert count_passing([{"passed": True}, {"passed": False}, "junk", None]) == 1

    def test_non_list_counts_zero(self):
        assert count_passing("nope") == 0


class TestSemanticWarning:
    def test_missing_oracle_is_a_warning(self):
        assert semantic_warning(_validation(semantic_verification={"verified_cases": 0}))

    def test_present_oracle_is_not_a_warning(self):
        assert semantic_warning(_validation(semantic_verification={"verified_cases": 2})) == []

    def test_malformed_oracle_is_treated_as_absent(self):
        """A reviewer must not crash on malformed evidence."""
        assert semantic_warning(_validation(semantic_verification="weird"))
