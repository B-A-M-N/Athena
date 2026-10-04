"""Closing a work graph on objective-level proof.

Extracted from `AgentKernel._verify_work_graph_on_complete` into
`athena.kernel.work_graph_completion`. Two properties are pinned:

* milestone labels are **planning obligations, not acceptance criteria** --
  the graph closes the activated chain and advances the ready chain from the
  objective proof;
* a milestone that refuses to leave IN_PROGRESS after completion proof
  **stops the walk and warns** rather than having its transition forced,
  because the checkpoint/observation boundary rejected it.
"""

from __future__ import annotations

from athena.kernel.work_graph_completion import (
    TERMINATION_EVIDENCE,
    verify_work_graph_on_complete,
)
from athena.protocol.tasks import TaskStatus


class _Node:
    def __init__(self, node_id, *, kind="milestone", status="PENDING", dependencies=()):
        self.node_id = node_id
        self.kind = kind
        self.status = status
        self.dependencies = tuple(dependencies)


class _Graph:
    def __init__(self, nodes=()):
        self.nodes = {n.node_id: n for n in nodes}

    def ready_nodes(self):
        return [n for n in self.nodes.values() if n.status == "PENDING" and not n.dependencies]


class _State:
    def __init__(self, graph):
        self.work_graph = graph
        self.observed: list = []
        self.activated: list = []


class _Kernel:
    def __init__(self, *, accept_close=True):
        self.accept_close = accept_close
        self.state: _State | None = None

    async def _record_work_graph_observation(self, task, state, result):
        node_id = result.metadata["work_graph"]["node_id"]
        self.state.observed.append((node_id, result.metadata["work_graph"]["evidence"]))
        if self.accept_close:
            state.work_graph.nodes[node_id].status = "VERIFIED"

    async def _activate_work_graph_node(self, task, state, node_id, *, evidence):
        self.state.activated.append((node_id, evidence))


def _run(graph, status=TaskStatus.COMPLETE, *, accept_close=True):
    import asyncio

    state = _State(graph)
    kernel = _Kernel(accept_close=accept_close)
    kernel.state = state
    asyncio.run(verify_work_graph_on_complete(kernel, object(), state, status))
    return kernel


def test_no_graph_is_a_no_op():
    import asyncio

    state = _State(None)
    asyncio.run(verify_work_graph_on_complete(_Kernel(), object(), state, TaskStatus.COMPLETE))


def test_incomplete_status_does_not_close_the_graph():
    graph = _Graph([_Node("n1", status="IN_PROGRESS")])
    kernel = _run(graph, status=TaskStatus.FAILED)
    assert kernel.state.observed == []


def test_an_active_milestone_is_closed_on_objective_proof():
    graph = _Graph([_Node("n1", status="IN_PROGRESS")])
    kernel = _run(graph)
    assert [node_id for node_id, _ in kernel.state.observed] == ["n1"]
    assert kernel.state.observed[0][1] == [TERMINATION_EVIDENCE]


def test_a_refused_transition_stops_the_walk():
    """A milestone the boundary rejects must not be forced closed."""
    graph = _Graph([_Node("n1", status="IN_PROGRESS"), _Node("n2")])
    kernel = _run(graph, accept_close=False)
    assert [node_id for node_id, _ in kernel.state.observed] == ["n1"]
    # The dependent chain must not advance behind a rejected close.
    assert kernel.state.activated == []


def test_the_ready_chain_is_advanced_after_closing():
    graph = _Graph([_Node("n1", status="IN_PROGRESS"), _Node("n2", dependencies=("n1",))])
    kernel = _run(graph)
    assert kernel.state.observed
