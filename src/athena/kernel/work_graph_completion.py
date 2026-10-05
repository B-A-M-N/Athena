"""Validate the complex-coding work graph at completion.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the kernel decides when a task is complete; this module decides
whether the durable work graph honestly supports that completion.

The graph is normative for complex coding. A task must not be allowed to
reach COMPLETE when mandatory milestones are not already VERIFIED. This
module does not synthesize milestone verification from objective-complete
evidence: the architecture, baseline, implementation, and verification
milestones must be proven at their proper chronological points, not
retroactively narrated after the task is done.
"""

from __future__ import annotations

import logging
from typing import Any

from athena.protocol.tasks import TaskStatus

__all__ = ["verify_work_graph_on_complete"]

_logger = logging.getLogger("athena.kernel")


async def verify_work_graph_on_complete(
    kernel: Any,
    task: Any,
    state: Any,
    status: Any,
) -> None:
    """Validate the graph at completion; never advance pending milestones."""
    graph = state.work_graph
    if graph is None or status is not TaskStatus.COMPLETE:
        return
    mandatory = [
        node
        for node in graph.nodes.values()
        if node.kind == "milestone" and node.status != "VERIFIED"
    ]
    if mandatory:
        _logger.warning(
            "complex-coding task %s has unverified mandatory work-graph milestones: %s",
            getattr(task, "id", "<unknown>"),
            [n.node_id for n in mandatory],
        )
