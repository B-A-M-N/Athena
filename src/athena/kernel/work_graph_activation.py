"""Advancing a work graph from governed execution progress.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the kernel decides *when* a turn may advance the graph; this module
owns the durable write, the evidence label, and the emitted event.

These are deliberately the *weak* graph transitions. Activation and
IN_PROGRESS progress claim that work started and produced a governed result
-- they never assert that an objective was proven. Only
:mod:`athena.kernel.work_graph_completion` may close a milestone, and only
after canonical objective proof; only
:mod:`athena.kernel.work_graph_observation` may admit a VERIFIED claim, and
only with resolvable ``service:`` evidence.

Keeping the weak transitions here means the kernel holds no graph-write
mechanics of its own, so there is exactly one owner that emits
``WorkGraphUpdated`` for progress.
"""

from __future__ import annotations

import logging
from typing import Any

__all__ = [
    "activate_next_work_graph_node",
    "activate_work_graph_node",
    "record_work_graph_execution_progress",
]

_logger = logging.getLogger("athena.kernel")


async def activate_next_work_graph_node(kernel: Any, task: Any, state: Any) -> None:
    """Activate the first ready node when the graph has one awaiting work."""
    graph = state.work_graph
    if graph is None:
        return
    ready = graph.ready_nodes()
    if not ready:
        return
    node = ready[0]
    if node.activated:
        return
    await activate_work_graph_node(
        kernel,
        task,
        state,
        node.node_id,
        evidence=(
            f"kernel-selected:{node.node_id}",
            f"dependencies:{','.join(node.dependencies)}",
        ),
    )


async def activate_work_graph_node(
    kernel: Any,
    task: Any,
    state: Any,
    node_id: str,
    *,
    evidence: tuple[str, ...] = (),
) -> None:
    """Record a kernel-selected milestone without claiming verification."""
    graph = state.work_graph
    if graph is None or node_id not in graph.nodes:
        return
    try:
        graph.activate(node_id, evidence=tuple(f"service:{item}" for item in evidence))
    except (KeyError, TypeError, ValueError) as exc:
        _logger.warning("invalid work graph activation ignored: %s", exc)
        return
    await kernel._task_store.update_metadata(task.id, {"_task_work_graph": graph.to_record()})
    await kernel._emit(
        "WorkGraphUpdated",
        {
            "graph": graph.to_record(),
            "digest": graph.digest(),
            "node_id": node_id,
            "status": graph.nodes[node_id].status,
        },
        task,
    )


async def record_work_graph_execution_progress(
    kernel: Any,
    task: Any,
    state: Any,
    result: Any,
) -> None:
    """Advance the active milestone from a governed successful result.

    This is progress evidence, never objective completion. The kernel's
    termination gate decides whether the active milestone may become
    VERIFIED after required acceptance criteria pass.
    """
    graph = state.work_graph
    if graph is None or not result.ok:
        return
    active = next(
        (
            node
            for node in graph.nodes.values()
            if node.kind == "milestone" and node.status == "IN_PROGRESS"
        ),
        None,
    )
    if active is None:
        return
    evidence = (f"service:capability_result:{result.call_id}:{result.capability_id}",)
    try:
        graph.update(active.node_id, status="IN_PROGRESS", evidence=evidence)
    except (KeyError, TypeError, ValueError) as exc:
        _logger.warning("work graph execution progress ignored: %s", exc)
        return
    await kernel._task_store.update_metadata(
        task.id,
        {"_task_work_graph": graph.to_record()},
    )
    await kernel._emit(
        "WorkGraphUpdated",
        {
            "graph": graph.to_record(),
            "digest": graph.digest(),
            "node_id": active.node_id,
            "status": "IN_PROGRESS",
            "evidence": list(evidence),
        },
        task,
    )
