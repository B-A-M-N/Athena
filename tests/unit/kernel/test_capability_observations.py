"""Capability facts derived from dispatch outcomes.

Extracted from `AgentKernel._record_capability_observations` into
`athena.kernel.capability_observations`. The attribution rules pinned here:

* an `unknown_capability` preflight failure is a gap established by *canonical
  dispatch*, not by the model's own claim;
* a capability must fail **repeatedly** before it becomes a
  `repeated_failure` need — one failure is noise, not a pattern;
* a success clears the failure count and increments successful turns, so a
  recovered capability stops penalising selection.
"""

from __future__ import annotations


from athena.kernel.capability_observations import (
    FAILURES_BEFORE_REPEATED_NEED,
    record_capability_observations,
)
from athena.protocol.context import SubstantiveStrain
from athena.protocol.messages import CapabilityResultBlock


class _State:
    def __init__(self):
        self.discovery_gaps: list = []
        self.capability_needs: list = []
        self.capability_failure_counts: dict = {}
        self.substantive_strain = SubstantiveStrain()
        self.graph_calls: list = []


class _Task:
    id = "task-1"


class _TaskStore:
    def __init__(self):
        self.writes: list = []

    async def update_metadata(self, task_id, metadata):
        self.writes.append((task_id, metadata))


class _Kernel:
    def __init__(self):
        self._task_store = _TaskStore()

    async def _record_work_graph_observation(self, task, state, result):
        state.graph_calls.append(("obs", result.call_id))

    async def _record_work_graph_execution_progress(self, task, state, result):
        state.graph_calls.append(("progress", result.call_id))


def _result(call_id="c1", capability_id="fs.read", *, ok=True, metadata=None):
    return CapabilityResultBlock(
        call_id=call_id,
        capability_id=capability_id,
        ok=ok,
        output="",
        error=None,
        metadata=dict(metadata or {}),
    )


async def _record(state, results):
    kernel = _Kernel()
    await record_capability_observations(kernel, _Task(), state, results)
    return kernel


class TestUnknownCapabilityBecomesAGap:
    async def test_preflight_unknown_capability_records_a_gap(self):
        state = _State()
        await _record(
            state,
            [
                _result(
                    ok=False,
                    metadata={
                        "preflight_failures": [
                            {"code": "unknown_capability", "capability_id": "ghost.tool"}
                        ]
                    },
                )
            ],
        )
        gaps = [g for g in state.discovery_gaps if g.get("required_capability") == "ghost.tool"]
        assert gaps and gaps[0]["kind"] == "missing_affordance"
        assert any("preflight:unknown_capability" in e for e in gaps[0]["evidence"])

    async def test_a_different_preflight_failure_is_not_a_gap(self):
        state = _State()
        await _record(
            state,
            [_result(ok=False, metadata={"preflight_failures": [{"code": "policy_denied"}]})],
        )
        assert state.discovery_gaps == []


class TestRepeatedFailure:
    async def test_a_single_failure_is_not_a_repeated_need(self):
        state = _State()
        await _record(state, [_result(call_id="c1", ok=False)])
        assert not [n for n in state.capability_needs if n.get("kind") == "repeated_failure"]

    async def test_repeated_failures_record_a_need_and_strain(self):
        state = _State()
        await _record(
            state,
            [_result(call_id=f"c{i}", ok=False) for i in range(FAILURES_BEFORE_REPEATED_NEED)],
        )
        needs = [n for n in state.capability_needs if n.get("kind") == "repeated_failure"]
        assert needs
        assert state.substantive_strain.repeated_failures >= 1

    async def test_the_need_carries_its_failure_evidence(self):
        state = _State()
        await _record(
            state,
            [_result(call_id=f"c{i}", ok=False) for i in range(FAILURES_BEFORE_REPEATED_NEED)],
        )
        need = next(n for n in state.capability_needs if n.get("kind") == "repeated_failure")
        assert any(e.startswith("failure_count:") for e in need["evidence"])


class TestRecovery:
    async def test_success_clears_the_failure_count_and_counts_the_turn(self):
        state = _State()
        await _record(state, [_result(call_id="c1", ok=False)])
        assert state.capability_failure_counts
        await _record(state, [_result(call_id="c2", ok=True)])
        assert "fs.read" not in state.capability_failure_counts
        assert state.substantive_strain.successful_turns == 1


class TestDurableWrite:
    async def test_derived_facts_are_persisted(self):
        state = _State()
        kernel = await _record(state, [_result(call_id="c1", ok=True)])
        task_id, metadata = kernel._task_store.writes[-1]
        assert task_id == "task-1"
        assert "_discovery_gaps" in metadata and "_capability_needs" in metadata

    async def test_derived_lists_are_bounded(self):
        state = _State()
        results = [
            _result(
                call_id=f"c{i}",
                capability_id=f"tool{i}",
                ok=False,
                metadata={
                    "preflight_failures": [
                        {"code": "unknown_capability", "capability_id": f"tool{i}"}
                    ]
                },
            )
            for i in range(60)
        ]
        await _record(state, results)
        assert len(state.discovery_gaps) <= 32
        assert len(state.capability_needs) <= 32
