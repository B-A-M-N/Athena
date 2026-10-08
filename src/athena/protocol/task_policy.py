"""Typed policy-intersection arithmetic (protocol/task boundary).

Extracted from ``protocol/tasks.py`` at a real ownership boundary: budget and
model-policy intersection/covering algebra is a neutral policy calculation, not
a lifecycle authority. ``protocol/tasks.py`` remains the canonical type owner.
"""

from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from typing import Any, Mapping

from athena.protocol.tasks import (
    ModelPolicy,
    ResourceBudget,
    ResourceBudgetCeiling,
    _NO_MODEL_INTERSECTION,
    intersect_unrestricted_sets,
)

__all__ = [
    "ResourceBudgetCeiling",
    "ModelPolicy",
    "intersect_resource_budgets",
    "resource_budget_covers",
    "intersect_model_policies",
    "model_policy_covers",
]


def _min_opt(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return min(a, b)


def intersect_resource_budgets(
    left: ResourceBudget | ResourceBudgetCeiling | Mapping[str, Any] | None,
    right: ResourceBudget | ResourceBudgetCeiling | Mapping[str, Any] | None,
) -> ResourceBudgetCeiling:
    """Intersect two budgets; omitted limits remain unbounded, not zero."""
    return _budget_ceiling_from_value(left).merged_with(_budget_ceiling_from_value(right))


def _budget_ceiling_from_value(
    value: ResourceBudget | ResourceBudgetCeiling | Mapping[str, Any] | None,
) -> ResourceBudgetCeiling:
    if isinstance(value, ResourceBudgetCeiling):
        return value
    if isinstance(value, ResourceBudget):
        return ResourceBudgetCeiling(
            max_agent_iterations=value.max_agent_iterations,
            max_input_tokens=value.max_input_tokens,
            max_output_tokens=value.max_output_tokens,
            max_cost_usd=value.max_cost_usd,
            max_wall_time=value.max_wall_time,
            max_children=value.max_children,
            max_child_depth=value.max_child_depth,
            max_parallel_model_calls=value.max_parallel_model_calls,
            max_parallel_executions=value.max_parallel_executions,
            max_artifact_bytes=value.max_artifact_bytes,
        )
    if not isinstance(value, Mapping):
        return ResourceBudgetCeiling()
    values: dict[str, Any] = {}
    for name in (
        "max_agent_iterations",
        "max_input_tokens",
        "max_output_tokens",
        "max_cost_usd",
        "max_wall_time",
        "max_children",
        "max_child_depth",
        "max_parallel_model_calls",
        "max_parallel_executions",
        "max_artifact_bytes",
    ):
        if name not in value or value[name] is None:
            continue
        raw = value[name]
        if name == "max_cost_usd":
            raw = Decimal(str(raw))
        elif name == "max_wall_time":
            raw = timedelta(seconds=float(raw))
        values[name] = raw
    return ResourceBudgetCeiling(**values)


def _budget_from_value(
    value: ResourceBudget | ResourceBudgetCeiling | Mapping[str, Any] | None,
) -> ResourceBudgetCeiling:
    """Backward-compatible private alias for callers in older integrations."""
    return _budget_ceiling_from_value(value)


def resource_budget_covers(
    upper: ResourceBudget | ResourceBudgetCeiling | Mapping[str, Any] | None,
    lower: ResourceBudget | ResourceBudgetCeiling | Mapping[str, Any] | None,
) -> bool:
    """Return whether every lower budget limit is within the upper limit."""
    if upper is None:
        return True
    a = _budget_from_value(upper)
    b = _budget_from_value(lower)
    for name in (
        "max_agent_iterations",
        "max_input_tokens",
        "max_output_tokens",
        "max_cost_usd",
        "max_wall_time",
        "max_children",
        "max_child_depth",
        "max_parallel_model_calls",
        "max_parallel_executions",
        "max_artifact_bytes",
    ):
        high = getattr(a, name)
        low = getattr(b, name)
        if high is not None and (low is None or low > high):
            return False
    return True


def _model_policy_value(value: ModelPolicy | Mapping[str, Any] | None) -> ModelPolicy:
    if isinstance(value, ModelPolicy):
        return value
    if not isinstance(value, Mapping):
        return ModelPolicy()
    cost = value.get("max_cost_usd")
    return ModelPolicy(
        role=str(value.get("role", "primary")),
        allowed=tuple(str(item) for item in value.get("allowed") or ()),
        require_tools=bool(value.get("require_tools", False)),
        privacy=str(value.get("privacy", "local-preferred")),
        max_cost_usd=Decimal(str(cost)) if cost not in (None, "") else None,
        routing_preference=str(value.get("routing_preference", "balanced")),
        min_quality_tier=(
            str(value["min_quality_tier"]) if value.get("min_quality_tier") is not None else None
        ),
        require_declared_quality=bool(value.get("require_declared_quality", False)),
        max_model_attempts=int(value.get("max_model_attempts", 2)),
    )


def _privacy_rank(value: str) -> int:
    return {"offline": 0, "local": 0, "local-preferred": 1, "local-pref": 1, "remote": 2}.get(
        str(value or "local-preferred"), 0
    )


def _quality_rank(value: str | None) -> int:
    return {"basic": 0, "standard": 1, "advanced": 2, "frontier": 3}.get(str(value), -1)


def intersect_model_policies(
    left: ModelPolicy | Mapping[str, Any] | None,
    right: ModelPolicy | Mapping[str, Any] | None,
) -> ModelPolicy:
    a = _model_policy_value(left)
    b = _model_policy_value(right)
    allowed = tuple(intersect_unrestricted_sets(set(a.allowed), set(b.allowed)))
    if a.allowed and b.allowed and not allowed:
        allowed = (_NO_MODEL_INTERSECTION,)
    floors = [item for item in (a.min_quality_tier, b.min_quality_tier) if item]
    floor = max(floors, key=_quality_rank) if floors else None
    return ModelPolicy(
        role=a.role if a.role == b.role else b.role if a.role == "primary" else a.role,
        allowed=tuple(sorted(allowed)),
        require_tools=a.require_tools or b.require_tools,
        privacy=(a.privacy if _privacy_rank(a.privacy) <= _privacy_rank(b.privacy) else b.privacy),
        max_cost_usd=_min_opt(a.max_cost_usd, b.max_cost_usd),
        routing_preference=(
            b.routing_preference if b.routing_preference != "balanced" else a.routing_preference
        ),
        min_quality_tier=floor,
        require_declared_quality=a.require_declared_quality or b.require_declared_quality,
        max_model_attempts=min(a.max_model_attempts, b.max_model_attempts),
    )


def model_policy_covers(
    upper: ModelPolicy | Mapping[str, Any] | None,
    lower: ModelPolicy | Mapping[str, Any] | None,
) -> bool:
    a = _model_policy_value(upper)
    b = _model_policy_value(lower)
    if (
        b.allowed not in {(_NO_MODEL_INTERSECTION,), ("__no_model_intersection__",)}
        and a.allowed
        and (not b.allowed or not set(b.allowed).issubset(a.allowed))
    ):
        return False
    if a.max_cost_usd is not None and (b.max_cost_usd is None or b.max_cost_usd > a.max_cost_usd):
        return False
    if _privacy_rank(b.privacy) > _privacy_rank(a.privacy):
        return False
    if a.min_quality_tier and _quality_rank(b.min_quality_tier) < _quality_rank(a.min_quality_tier):
        return False
    if a.require_tools and not b.require_tools:
        return False
    if a.require_declared_quality and not b.require_declared_quality:
        return False
    if b.max_model_attempts > a.max_model_attempts:
        return False
    if a.role != "primary" and b.role != a.role:
        return False
    return True
