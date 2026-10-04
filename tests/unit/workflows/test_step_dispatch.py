"""Step-item dispatch: external-outcome settlement and recovery classification.

Extracted from `WorkflowExecutor._run_step` into
`athena.workflows.step_dispatch`.  The invariants pinned here are the ones
that decide whether a workflow may continue past a failed step:

* **an unknown external outcome is never an ordinary failure** -- it forces
  recovery, because continuing would let a later retry redispatch a side
  effect that was never reconciled;
* a 5xx response to an APPLY_FAILED call is treated as an unknown outcome,
  not a clean refusal (the side effect may still have landed);
* the declarative reference resolver resolves data only, never code.
"""

from __future__ import annotations

from types import SimpleNamespace

from athena.workflows.step_dispatch import (
    external_effect_is_settled,
    mutation_truth,
    requires_external_recovery,
    resolve_values,
)


def _result(*, metadata=None, error=None):
    return SimpleNamespace(metadata=dict(metadata or {}), error=error)


class TestExternalEffectSettled:
    def test_completed_external_effect_counts_as_mutated(self):
        assert external_effect_is_settled({"external_effect": {"status": "COMPLETED"}}) is True

    def test_compensation_verified_counts(self):
        assert (
            external_effect_is_settled({"external_effect": {"status": "COMPENSATION_VERIFIED"}})
            is True
        )

    def test_in_flight_external_effect_is_not_settled(self):
        assert external_effect_is_settled({"external_effect": {"status": "APPLYING"}}) is False

    def test_rejected_external_effect_is_not_settled(self):
        assert (
            external_effect_is_settled({"external_effect": {"status": "COMPENSATION_REJECTED"}})
            is False
        )

    def test_plain_mutation_flag_counts(self):
        assert external_effect_is_settled({"mutation": True}) is True

    def test_empty_metadata_is_not_settled(self):
        assert external_effect_is_settled({}) is False


class TestRequiresExternalRecovery:
    def test_unknown_outcome_forces_recovery(self):
        result = _result(metadata={"external_effect": {"status": "RECOVERY_REQUIRED"}})
        assert requires_external_recovery(result, {}) is True

    def test_verify_failure_forces_recovery(self):
        result = _result(metadata={"external_effect": {"status": "VERIFY_FAILED"}})
        assert requires_external_recovery(result, {}) is True

    def test_apply_failure_with_a_2xx_response_is_a_clean_failure(self):
        """A clean refusal means nothing landed, so the step may fail normally."""
        result = _result(
            metadata={"external_effect": {"status": "APPLY_FAILED", "response": {"status": 400}}}
        )
        assert requires_external_recovery(result, {}) is False

    def test_apply_failure_with_a_5xx_response_is_recovery(self):
        """A server error means the outcome is genuinely unknown."""
        result = _result(
            metadata={"external_effect": {"status": "APPLY_FAILED", "response": {"status": 503}}}
        )
        assert requires_external_recovery(result, {}) is True

    def test_recovery_wording_in_an_apply_phase_forces_recovery(self):
        result = _result(error="outcome is uncertain")
        assert requires_external_recovery(result, {"phase": "apply"}) is True

    def test_recovery_wording_outside_a_mutating_phase_does_not(self):
        result = _result(error="outcome is uncertain")
        assert requires_external_recovery(result, {"phase": "plan"}) is False


class TestMutationTruth:
    def test_explicit_unknown_mutation_is_reported(self):
        result = _result(metadata={"mutation_unknown": True})
        known, unknown = mutation_truth(result, {})
        assert unknown is True

    def test_a_clean_capability_call_may_mutate_nothing(self):
        known, unknown = mutation_truth(_result(), {})
        assert unknown is False


class TestResolveReference:
    def test_dollar_item_resolves_the_current_item(self):
        assert resolve_values("$item", {}, {}, {"path": "/tmp"}) == {"path": "/tmp"}

    def test_dollar_key_resolves_from_inputs(self):
        assert resolve_values("$name", {"name": "alpha"}, {}) == "alpha"

    def test_outputs_require_their_prefix(self):
        """Outputs are namespaced so a bare key cannot shadow an input."""
        assert resolve_values("$outputs.result", {}, {"result": 7}) == 7

    def test_dollar_key_resolves_from_inputs_alias(self):
        assert resolve_values("$inputs.name", {"name": "alpha"}, {}) == "alpha"

    def test_literals_pass_through_unchanged(self):
        assert resolve_values("plain", {}, {}) == "plain"
        assert resolve_values(5, {}, {}) == 5

    def test_nested_structures_resolve_recursively(self):
        resolved = resolve_values({"a": ["$x", {"b": "$y"}]}, {"x": 1, "y": 2}, {})
        assert resolved == {"a": [1, {"b": 2}]}

    def test_unknown_reference_passes_through_unchanged(self):
        """An unresolved key is returned verbatim rather than silently nulled,
        so a typo surfaces as a visible argument instead of an empty value."""
        assert resolve_values("$missing", {}, {}) == "$missing"
