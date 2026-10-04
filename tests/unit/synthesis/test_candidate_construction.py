"""Generated-capability construction grants nothing.

Split from `SynthesisEngine.synthesize` into
`athena.synthesis.candidate_construction`.  The invariant pinned here is that
**construction confers no authority**: a freshly built candidate carries a
fixed minimal effective-effect authority regardless of what the caller asked
for, and no validation state at all.  It becomes callable only through the
separate validation path, so a request cannot smuggle write or network
authority in by naming it at creation time.
"""

from __future__ import annotations

import pytest

from athena.protocol.capabilities import EffectClass
from athena.synthesis.candidate_construction import (
    GENERATED_EFFECTIVE_AUTHORITY,
    build_generated_capability,
)


def _cap(**kwargs):
    base = {"name": "tool", "description": "d", "code": "print(1)"}
    base.update(kwargs)
    return build_generated_capability(**base)


class TestConstructionGrantsNoAuthority:
    def test_effective_authority_is_fixed_regardless_of_requested_effects(self):
        """A caller asking for write authority does not get it at creation."""
        assert _cap(effects={"write_local"}).effective_effects == GENERATED_EFFECTIVE_AUTHORITY

    def test_the_authority_ceiling_is_local_read_and_execute(self):
        assert GENERATED_EFFECTIVE_AUTHORITY <= {
            EffectClass.READ_LOCAL,
            EffectClass.EXECUTE,
        }

    def test_no_validation_state_at_construction(self):
        assert _cap().validation == {}

    def test_requested_effects_are_recorded_but_do_not_grant(self):
        """The declared surface is retained for review; authority is not."""
        cap = _cap(effects={"write_local"})
        assert "write_local" in {str(value) for value in cap.effects}
        assert "write_local" not in {str(value) for value in cap.effective_effects}


class TestRuntimeValidation:
    @pytest.mark.parametrize("runtime", ["python", "python_persistent"])
    def test_supported_runtimes_are_accepted(self, runtime):
        assert _cap(runtime=runtime).runtime == runtime

    def test_an_unsupported_runtime_is_refused(self):
        with pytest.raises(ValueError, match="unsupported generated runtime"):
            _cap(runtime="javascript")


class TestDerivedIdentity:
    def test_an_explicit_id_is_kept_and_marked_as_given(self):
        cap = _cap(capability_id="fixed-id")
        assert cap.id == "fixed-id"
        assert cap.id_generated is False

    def test_a_generated_id_is_derived_and_stable(self):
        first, second = _cap(), _cap()
        assert first.id_generated is True
        assert first.id == second.id
        assert first.id.startswith("synth_")

    def test_content_changes_change_the_derived_id(self):
        assert _cap(code="print(2)").id != _cap(code="print(1)").id


class TestRecordNormalization:
    def test_required_capabilities_are_deduplicated_and_sorted(self):
        cap = _cap(required_capabilities=["b", "a", "a"])
        assert list(cap.required_capabilities) == ["a", "b"]

    def test_representative_inputs_are_bounded(self):
        cap = _cap(representative_inputs=[{"i": i} for i in range(100)])
        assert len(cap.representative_inputs) == 32

    def test_validation_cases_are_copied_at_the_top_level(self):
        """The case list is rebuilt, so appending to the caller's list does
        not extend the record."""
        cases = [{"args": {"a": 1}}]
        cap = _cap(validation_cases=cases)
        cases.append({"args": {"b": 2}})
        assert len(cap.validation_cases) == 1
        assert cap.validation_cases[0]["args"] == {"a": 1}

    def test_family_id_defaults_to_the_generated_name(self):
        assert _cap(name="tool").family_id == "generated:tool"

    def test_family_id_can_come_from_provenance(self):
        assert _cap(provenance={"family_id": "pf"}).family_id == "pf"
