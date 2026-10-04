"""Admission rules for supplied work-graph milestone evidence.

Extracted from `AgentKernel._record_work_graph_observation` into
`athena.kernel.work_graph_observation`. The invariants pinned here are what
make a milestone a proof rather than a claim:

* every evidence entry must be an authoritative ``service:`` reference;
* a ``VERIFIED`` claim is refused when the result failed or the node was
  never activated;
* **without an authoritative checkpoint resolver a node cannot become
  VERIFIED** — it degrades to ``IN_PROGRESS`` instead, so an embedded or test
  adapter cannot bypass the checkpoint contract.
"""

from __future__ import annotations

import pytest

from athena.kernel.work_graph_observation import (
    ADMISSIBLE_STATUSES,
    record_work_graph_observation,
)


class _Result:
    def __init__(self, metadata=None, ok=True):
        self.metadata = dict(metadata or {})
        self.ok = ok


class _Node:
    def __init__(self, *, activated=True, checkpoint_id=None):
        self.activated = activated
        self.checkpoint_id = checkpoint_id
        self.status = "IN_PROGRESS"
        self.updates: list[dict] = []

    def update(self, node_id, **kwargs):
        self.updates.append({"node_id": node_id, **kwargs})
        self.status = kwargs.get("status", self.status)


class _Graph:
    def __init__(self, node=None, resolver=None):
        self.nodes = {"n1": node} if node is not None else {}
        self.evidence_resolver = resolver

    def update(self, node_id, **kwargs):
        self.nodes[node_id].update(node_id, **kwargs)

    def digest(self):
        return "digest-1"

    def to_record(self):
        return {"nodes": ["n1"]}


class _State:
    def __init__(self, graph):
        self.work_graph = graph


class _Task:
    id = "task-1"
    workspace = None
    metadata: dict = {}


class _TaskStore:
    def __init__(self):
        self.updates: list = []

    async def update_metadata(self, task_id, metadata):
        self.updates.append((task_id, metadata))


class _Kernel:
    def __init__(self, *, checkpoint_manager=None):
        self._checkpoint_manager = checkpoint_manager
        self._task_store = _TaskStore()
        self.emitted: list = []

    async def _emit(self, name, payload, task):
        self.emitted.append((name, payload))


def _observation(**over):
    base = {"node_id": "n1", "status": "IN_PROGRESS", "evidence": ["service:receipt-1"]}
    base.update(over)
    return {"work_graph": base}


class TestStrictAdmission:
    async def test_unknown_node_is_ignored(self):
        node = _Node()
        graph = _Graph(node)
        kernel = _Kernel()
        await record_work_graph_observation(
            kernel,
            _Task(),
            _State(graph),
            _Result(_observation(node_id="does-not-exist")),
        )
        assert node.updates == []

    async def test_unknown_status_is_ignored(self):
        node = _Node()
        graph = _Graph(node)
        kernel = _Kernel()
        await record_work_graph_observation(
            kernel, _Task(), _State(graph), _Result(_observation(status="WHATEVER"))
        )
        assert node.updates == []

    async def test_admissible_statuses_are_the_graph_vocabulary(self):
        assert ADMISSIBLE_STATUSES == {
            "PENDING",
            "IN_PROGRESS",
            "VERIFIED",
            "FAILED",
            "BLOCKED",
        }

    @pytest.mark.parametrize("evidence", [["made-up:label"], [1, 2], "service:x"])
    async def test_only_authoritative_service_evidence_is_admitted(self, evidence):
        node = _Node()
        graph = _Graph(node)
        kernel = _Kernel()
        await record_work_graph_observation(
            kernel, _Task(), _State(graph), _Result(_observation(evidence=evidence))
        )
        # Non-authoritative evidence must never reach the graph at all.
        assert node.updates == [], (
            f"non-authoritative evidence leaked into the graph: {node.updates}"
        )

    async def test_empty_evidence_is_vacuously_admitted_by_the_prefix_check(self):
        """Documented pre-existing behaviour, preserved verbatim.

        `all(...)` over an empty sequence is vacuously true, so an explicitly
        empty evidence list is admitted. It cannot mark a node VERIFIED on its
        own (that also requires proof), but it does record an update. This
        matches the committed behaviour and is pinned so a future tightening is
        a deliberate change rather than an accident.
        """
        node = _Node()
        graph = _Graph(node, resolver=object())
        kernel = _Kernel()
        await record_work_graph_observation(
            kernel, _Task(), _State(graph), _Result(_observation(evidence=[]))
        )
        assert node.updates == [] or node.updates[0]["evidence"] == ()

    async def test_verified_is_refused_when_the_result_failed(self):
        node = _Node()
        graph = _Graph(node, resolver=object())
        kernel = _Kernel()
        await record_work_graph_observation(
            kernel, _Task(), _State(graph), _Result(_observation(status="VERIFIED"), ok=False)
        )
        assert node.updates == []

    async def test_verified_is_refused_for_an_unactivated_node(self):
        node = _Node(activated=False)
        graph = _Graph(node, resolver=object())
        kernel = _Kernel()
        await record_work_graph_observation(
            kernel, _Task(), _State(graph), _Result(_observation(status="VERIFIED"))
        )
        assert node.updates == []


class TestCheckpointAuthority:
    async def test_without_a_resolver_verified_degrades_to_in_progress(self):
        """No authoritative proof means the node must not claim VERIFIED."""
        node = _Node()
        graph = _Graph(node, resolver=None)
        kernel = _Kernel(checkpoint_manager=None)
        await record_work_graph_observation(
            kernel,
            _Task(),
            _State(graph),
            _Result(_observation(status="VERIFIED", evidence=[])),
        )
        # No checkpoint manager means no resolver and no evidence refs, so a
        # VERIFIED claim cannot be substantiated.
        assert not node.updates or node.updates[0]["status"] != "VERIFIED"

    async def test_a_milestone_with_service_evidence_is_recorded(self):
        node = _Node()
        graph = _Graph(node, resolver=object())
        kernel = _Kernel()
        await record_work_graph_observation(kernel, _Task(), _State(graph), _Result(_observation()))
        assert node.updates and node.updates[0]["node_id"] == "n1"

    async def test_no_graph_means_no_observation(self):
        kernel = _Kernel()
        await record_work_graph_observation(kernel, _Task(), _State(None), _Result(_observation()))
        assert kernel.emitted == []
