"""Closing a work graph once the objective itself is proven.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the kernel decides when a task is complete; this module decides what
that completion means for the graph.

The invariant is easy to get wrong. A long task's milestone labels are
**planning obligations, not separate user-visible acceptance criteria.** Once
the kernel/reality boundary has proved the whole objective, the graph closes
the already-activated chain and then advances the dependent ready chain using
that same objective-level proof.

Two safeguards keep this honest:

* each milestone still gets its own durable checkpoint and evidence event, so
  nothing is closed on the strength of the objective proof alone;
* if a milestone refuses to leave IN_PROGRESS after completion proof, the walk
  stops and warns rather than forcing the transition -- the checkpoint or
  observation boundary has rejected it, and overriding that would be a lie.

  That guard is also what terminates the loop. Removing it does not merely
  drop the warning: a milestone that stays IN_PROGRESS is re-selected on every
  iteration, so the walk spins forever. This was confirmed by mutation --
  removing the check hangs the test run.
"""

from __future__ import annotations

import logging
from typing import Any

from athena.protocol.messages import CapabilityResultBlock
from athena.protocol.tasks import TaskStatus

__all__ = ["verify_work_graph_on_complete"]

_logger = logging.getLogger("athena.kernel")

#: The evidence label a termination-driven milestone close cites.
TERMINATION_EVIDENCE = "service:termination:objective-complete"


async def verify_work_graph_on_complete(
    kernel: Any,
    task: Any,
    state: Any,
    status: Any,
) -> None:
    """Close the graph after canonical objective proof."""
    graph = state.work_graph
    if graph is None or status is not TaskStatus.COMPLETE:
        return
    # Close the current active node first, then walk the dependency graph.
    while True:
        active = next(
            (
                node
                for node in graph.nodes.values()
                if node.kind == "milestone" and node.status == "IN_PROGRESS"
            ),
            None,
        )
        if active is not None:
            await kernel._record_work_graph_observation(
                task,
                state,
                CapabilityResultBlock(
                    call_id=f"termination:work-graph:{active.node_id}",
                    capability_id="termination",
                    ok=True,
                    metadata={
                        "work_graph": {
                            "node_id": active.node_id,
                            "status": "VERIFIED",
                            "evidence": [TERMINATION_EVIDENCE],
                        }
                    },
                ),
            )
            if graph.nodes[active.node_id].status == "IN_PROGRESS":
                _logger.warning(
                    "work graph milestone %s remained in progress after completion proof; "
                    "checkpoint or observation boundary rejected the transition",
                    active.node_id,
                )
                return
            continue
        ready = graph.ready_nodes()
        if not ready:
            break
        node = ready[0]
        await kernel._activate_work_graph_node(
            task,
            state,
            node.node_id,
            evidence=(
                f"kernel-completion-chain:{node.node_id}",
                f"dependencies:{','.join(node.dependencies)}",
            ),
        )
