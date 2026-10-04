"""What a run is allowed to teach.

Split from `KnowledgePipeline._propose_workflow` into
`athena.knowledge.workflow_proposal`.  The retention rules are deliberately
conservative and are pinned here:

* control-plane and synthesis calls are never retained -- replaying them
  automatically would create an unbounded or task-owned loop;
* a sequence must be long enough to be a procedure and short enough for an
  operator to audit;
* nothing here promotes a candidate.
"""

from __future__ import annotations

from athena.knowledge.workflow_proposal import (
    MAX_PROCEDURAL_CALLS,
    MIN_PROCEDURAL_CALLS,
    NON_PROCEDURAL_CAPABILITIES,
)


class TestExcludedCapabilities:
    def test_control_plane_and_synthesis_are_excluded(self):
        excluded = {"delegate", "workflow", "scratch", "synthesis", "capsule"}
        assert excluded <= set(NON_PROCEDURAL_CAPABILITIES)

    def test_ordinary_capabilities_are_not_excluded(self):
        for capability in ("fs.read", "execute", "research.search", "git.log"):
            assert capability not in NON_PROCEDURAL_CAPABILITIES


class TestSequenceBounds:
    def test_a_single_call_is_not_a_procedure(self):
        assert MIN_PROCEDURAL_CALLS >= 2

    def test_the_upper_bound_keeps_a_sequence_reviewable(self):
        assert MAX_PROCEDURAL_CALLS <= 32

    def test_the_bounds_bracket_the_useful_range(self):
        assert MIN_PROCEDURAL_CALLS < MAX_PROCEDURAL_CALLS
