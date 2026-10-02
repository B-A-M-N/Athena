"""Bounded, service-owned task classification tags."""

from __future__ import annotations

from athena.protocol.tasks import TaskSpec

__all__ = ["normalized_task_tags"]


def _bounded(value: object, limit: int = 128) -> str:
    return str(value or "").strip().casefold()[:limit]


def normalized_task_tags(task: TaskSpec) -> tuple[str, ...]:
    """Return declared classification tags, never arbitrary metadata values.

    Only service-owned classification fields and typed acceptance-criteria
    requirement identifiers are admitted.  Full caller metadata is excluded so
    model arguments cannot inject skills or leak high-entropy values.
    """
    plan = task.execution_plan
    tags = [
        "work_class:" + _bounded(getattr(getattr(plan, "work_class", None), "value", "")),
        "speculation_depth:"
        + _bounded(getattr(getattr(plan, "speculation_depth", None), "value", "")),
        "mutation_mode:" + _bounded(getattr(getattr(plan, "isolation_floor", None), "value", "")),
    ]
    if task.workspace is not None:
        tags.append("execution_backend:" + _bounded(task.workspace.execution_backend or "local"))
    for criterion in task.acceptance_criteria:
        if criterion.evidence_required:
            tags.append("evidence_required:" + _bounded(criterion.id))
    if task.capability_policy is not None:
        if task.capability_policy.deny:
            tags.append("capability_policy:restricted")
    return tuple(dict.fromkeys(tag for tag in tags if _bounded(tag)))
