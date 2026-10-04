"""The default milestone template for a complex-coding work graph.

Split out of :mod:`athena.kernel.kernel` at a real ownership boundary: the
kernel decides *whether* a task gets a work graph; this module owns the
shape that graph starts as.

The template is ordered so each milestone's acceptance criterion is
independently checkable, and dependencies encode the order that makes the
graph meaningful rather than a checklist:

``architecture`` -> ``baseline`` -> ``implementation`` -> ``verification``

The ``baseline`` milestone matters more than it looks: establishing current
behavior and a misleading-failure baseline is what stops a later milestone
from "verifying" against a regression it introduced itself.
"""

from __future__ import annotations

from typing import Any

__all__ = ["COMPLEX_CODING", "WORK_CLASS_KEY", "build_default_work_graph"]

#: Task-metadata key naming the work class.
WORK_CLASS_KEY = "_athena_work_class"

#: The only work class that earns a work graph.
COMPLEX_CODING = "complex_coding"


def build_default_work_graph(task: Any, *, evidence_resolver: Any = None) -> Any:
    """Build and initialize the default complex-coding work graph."""
    from athena.tasks.work_graph import TaskWorkGraph

    graph = TaskWorkGraph(task.id, evidence_resolver=evidence_resolver)
    graph.initialize(
        objective=task.objective,
        acceptance_criteria=tuple(
            criterion.id for criterion in task.acceptance_criteria if criterion.required
        ),
    )
    graph.add_milestone(
        "architecture",
        title="discover architecture, dependencies, and affected subsystems",
        acceptance_criteria=("affected subsystems and dependency edges are identified",),
    )
    graph.add_milestone(
        "baseline",
        title="establish current behavior and misleading-failure baseline",
        dependencies=("architecture",),
        acceptance_criteria=("baseline behavior and uncertainty are recorded",),
    )
    graph.add_milestone(
        "implementation",
        title="implement the materially changed hypothesis",
        dependencies=("baseline",),
        acceptance_criteria=("all required implementation milestones are proven",),
    )
    graph.add_milestone(
        "verification",
        title="verify objective obligations and checkpoint the candidate",
        dependencies=("implementation",),
        acceptance_criteria=("independent objective proof is available",),
    )
    return graph


def evidence_resolver_for(checkpoint_manager: Any) -> Any:
    """The authoritative checkpoint resolver, or None when unavailable."""
    if checkpoint_manager is None:
        return None
    from athena.causal.checkpoint import CheckpointEvidenceResolution

    return CheckpointEvidenceResolution(checkpoint_manager)
