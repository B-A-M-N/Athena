"""The work graph validates at completion; it never retroactively verifies.

Before this contract, `verify_work_graph_on_complete` advanced pending
milestones and marked them VERIFIED using the objective-complete signal.
That allowed a task to mutate immediately, reach COMPLETE, and then
retroactively claim architecture/baseline/implementation/verification proof.
The graph is now a validator: incomplete mandatory milestones block the
completion path from claiming a real development chronology.
"""

from __future__ import annotations

import logging


from athena.kernel.work_graph_completion import verify_work_graph_on_complete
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


class _Kernel:
    def __init__(self):
        self.state = None

    async def _record_work_graph_observation(self, task, state, result):
        self.state = state
        state.observed.append(result)

    async def _activate_work_graph_node(self, task, state, node_id, *, evidence):
        self.state = state


def _run(graph, status=TaskStatus.COMPLETE):
    import asyncio

    state = _State(graph)
    kernel = _Kernel()
    asyncio.run(verify_work_graph_on_complete(kernel, object(), state, status))
    return kernel, state


def test_no_graph_is_a_no_op():
    state = _State(None)
    import asyncio

    asyncio.run(verify_work_graph_on_complete(_Kernel(), object(), state, TaskStatus.COMPLETE))


def test_incomplete_status_does_not_validate_the_graph():
    graph = _Graph([_Node("n1", status="IN_PROGRESS")])
    kernel, state = _run(graph, status=TaskStatus.FAILED)
    assert state.observed == []


def test_completed_task_does_not_retroactively_verify_pending_milestones():
    """Pending milestones stay pending after objective-complete proof."""
    graph = _Graph(
        [
            _Node("architecture", status="PENDING"),
            _Node("baseline", status="PENDING", dependencies=("architecture",)),
            _Node("implementation", status="PENDING", dependencies=("baseline",)),
            _Node("verification", status="PENDING", dependencies=("implementation",)),
        ]
    )
    kernel, state = _run(graph)
    assert state.observed == []
    assert [n.status for n in graph.nodes.values()] == ["PENDING"] * 4


def test_completed_task_does_not_retroactively_verify_active_milestone():
    """An IN_PROGRESS milestone is not closed by the objective-complete signal."""
    graph = _Graph([_Node("n1", status="IN_PROGRESS")])
    kernel, state = _run(graph)
    assert state.observed == []
    assert graph.nodes["n1"].status == "IN_PROGRESS"


def test_fully_verified_graph_passes_validation_without_new_observations():
    graph = _Graph(
        [
            _Node("architecture", status="VERIFIED"),
            _Node("baseline", status="VERIFIED", dependencies=("architecture",)),
            _Node("implementation", status="VERIFIED", dependencies=("baseline",)),
            _Node("verification", status="VERIFIED", dependencies=("implementation",)),
        ]
    )
    kernel, state = _run(graph)
    assert state.observed == []
    assert all(n.status == "VERIFIED" for n in graph.nodes.values())


def test_incomplete_milestones_are_logged_for_operator_visibility(caplog):
    graph = _Graph([_Node("n1", status="IN_PROGRESS")])
    with caplog.at_level(logging.WARNING, logger="athena.kernel"):
        _run(graph)
    assert any("unverified mandatory work-graph milestones" in r.message for r in caplog.records)
