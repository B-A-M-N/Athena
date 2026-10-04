"""Progressive capability disclosure contracts.

Extracted from `ContextRetrieval._select_relevant_capabilities` into
`athena.context.disclosure`.  Two rules are pinned here because they are easy
to break silently:

* reflection must stay visible on every work-bearing surface, so the model
  can always expand what it searches for;
* a search miss on an action-shaped turn falls back to a bounded bundle
  rather than failing closed — but only for turns that are *not* definitely
  response-only.
"""

from __future__ import annotations

from athena.context.disclosure import (
    REFLECTION_CAPABILITY_ID,
    ensure_reflection_visible,
    fallback_bundle,
)


def _descriptor(identifier: str):
    from athena.protocol.capabilities import CapabilityDescriptor

    return CapabilityDescriptor(
        id=identifier, description=identifier, input_schema={"type": "object"}
    )


class TestEnsureReflectionVisible:
    def test_adds_reflection_when_absent(self):
        selected = [_descriptor("fs.read")]
        assert [
            d.id
            for d in ensure_reflection_visible(
                selected, selected + [_descriptor(REFLECTION_CAPABILITY_ID)]
            )
        ] == [
            "fs.read",
            REFLECTION_CAPABILITY_ID,
        ]

    def test_is_idempotent(self):
        both = [_descriptor("fs.read"), _descriptor(REFLECTION_CAPABILITY_ID)]
        assert ensure_reflection_visible(both, both) == both

    def test_no_reflection_available_leaves_selection_unchanged(self):
        selected = [_descriptor("fs.read")]
        assert ensure_reflection_visible(selected, selected) == selected


class TestFallbackBundle:
    def _task(self, objective: str):
        from athena.protocol.tasks import TaskSpec

        return TaskSpec(id="t1", objective=objective)

    def test_debugging_objective_gets_a_repair_bundle(self):
        descriptors = [
            _descriptor("fs"),
            _descriptor("execute"),
            _descriptor("diagnostics"),
            _descriptor("git"),
            _descriptor(REFLECTION_CAPABILITY_ID),
        ]
        ids = [d.id for d in fallback_bundle(descriptors, self._task("fix the failing test"))]
        assert "diagnostics" in ids
        assert REFLECTION_CAPABILITY_ID in ids

    def test_bundle_stays_bounded_and_never_expands_to_everything(self):
        descriptors = [_descriptor(f"cap_{i}") for i in range(40)]
        bundle = fallback_bundle(descriptors, self._task("fix the failing test"))
        assert len(bundle) < len(descriptors)

    def test_reflection_is_present_even_when_nothing_else_matches(self):
        descriptors = [_descriptor(REFLECTION_CAPABILITY_ID)]
        assert [d.id for d in fallback_bundle(descriptors, self._task("something unrelated"))] == [
            REFLECTION_CAPABILITY_ID
        ]

    def test_empty_inventory_yields_empty_bundle(self):
        assert fallback_bundle([], self._task("fix the failing test")) == []
