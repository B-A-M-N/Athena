"""Delegation resource-budget merge (field-presence ceiling semantics)."""

from __future__ import annotations

from athena.protocol.tasks import ResourceBudget, ResourceBudgetCeiling, TaskSpec, TaskStatus

__all__ = ["_merged_budget"]


def _merged_budget(
    parent: TaskSpec,
    child: ResourceBudget | ResourceBudgetCeiling | None,
    *,
    default_depth: int,
    default_children: int,
) -> ResourceBudget:
    """Intersect explicit ceilings before materializing concrete limits.

    A concrete ``ResourceBudget`` cannot distinguish omission from an explicit
    protocol default, so delegation converts the child request to ceiling
    form first. An explicit depth of 1 therefore remains an explicit cap.
    """
    base = parent.resource_budget or ResourceBudget()
    if isinstance(child, ResourceBudgetCeiling):
        desired_ceiling = child
    elif isinstance(child, ResourceBudget):
        # A concrete ResourceBudget from a decoded durable row: convert to
        # ceiling form using the field values it carries (omitted optional
        # fields are already None on that type).
        desired_ceiling = ResourceBudgetCeiling(
            max_agent_iterations=child.max_agent_iterations,
            max_input_tokens=child.max_input_tokens,
            max_output_tokens=child.max_output_tokens,
            max_cost_usd=child.max_cost_usd,
            max_wall_time=child.max_wall_time,
            max_children=child.max_children,
            max_child_depth=child.max_child_depth,
            max_parallel_model_calls=child.max_parallel_model_calls,
            max_parallel_executions=child.max_parallel_executions,
            max_artifact_bytes=child.max_artifact_bytes,
        )
    else:
        desired_ceiling = ResourceBudgetCeiling()
    base_ceiling = ResourceBudgetCeiling(
        max_agent_iterations=base.max_agent_iterations,
        max_input_tokens=base.max_input_tokens,
        max_output_tokens=base.max_output_tokens,
        max_cost_usd=base.max_cost_usd,
        max_wall_time=base.max_wall_time,
        max_children=base.max_children,
        max_child_depth=base.max_child_depth,
        max_parallel_model_calls=base.max_parallel_model_calls,
        max_parallel_executions=base.max_parallel_executions,
        max_artifact_bytes=base.max_artifact_bytes,
    )
    ceiling = base_ceiling.merged_with(desired_ceiling)
    children = ceiling.max_children if ceiling.max_children is not None else default_children
    base_depth = base.max_child_depth if base.max_child_depth is not None else default_depth
    depth = min(base_depth, ceiling.max_child_depth) if ceiling.max_child_depth is not None else base_depth
    return ResourceBudget(
        max_agent_iterations=ceiling.max_agent_iterations,
        max_input_tokens=ceiling.max_input_tokens,
        max_output_tokens=ceiling.max_output_tokens,
        max_cost_usd=ceiling.max_cost_usd,
        max_wall_time=ceiling.max_wall_time,
        max_children=children,
        max_child_depth=max(0, depth - 1),
        max_parallel_model_calls=ceiling.max_parallel_model_calls,
        max_parallel_executions=ceiling.max_parallel_executions,
        max_artifact_bytes=ceiling.max_artifact_bytes,
    )


def _status_of(task: TaskSpec) -> TaskStatus:
    if task is None:
        return TaskStatus.CANCELLED
    meta = task.metadata or {}
    raw = meta.get("status")
    if raw:
        try:
            return TaskStatus(raw)
        except ValueError:
            pass
    return TaskStatus.CREATED
