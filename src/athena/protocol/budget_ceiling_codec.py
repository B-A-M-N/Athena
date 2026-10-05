"""Canonical budget-ceiling codec using field presence semantics."""

from __future__ import annotations

from decimal import Decimal
from datetime import timedelta
from typing import Any

from athena.protocol.task_codec import _int, _mapping, _optional_int
from athena.protocol.tasks import ResourceBudgetCeiling

__all__ = ["decode_budget_ceiling"]


def decode_budget_ceiling(raw: Any) -> "ResourceBudgetCeiling":
    """Decode a budget ceiling using FIELD PRESENCE, not concrete defaults.

    A missing field means unbounded; an explicitly supplied value equal to
    the ResourceBudget default is still an explicit cap. This is the only
    representation that preserves the distinction through delegation
    admission.
    """
    data = _mapping(raw, "resource_budget")
    if data is None:
        return ResourceBudgetCeiling()
    wall = data.get("max_wall_time")
    cost = data.get("max_cost_usd")
    return ResourceBudgetCeiling(
        max_agent_iterations=(
            _int(data["max_agent_iterations"], 50) if "max_agent_iterations" in data else None
        ),
        max_input_tokens=_optional_int(data.get("max_input_tokens")),
        max_output_tokens=_optional_int(data.get("max_output_tokens")),
        max_cost_usd=Decimal(str(cost)) if cost not in (None, "") else None,
        max_wall_time=timedelta(seconds=float(wall)) if wall not in (None, "") else None,
        max_children=_int(data["max_children"], 4) if "max_children" in data else None,
        max_child_depth=_int(data["max_child_depth"], 1) if "max_child_depth" in data else None,
        max_parallel_model_calls=(
            _int(data["max_parallel_model_calls"], 4) if "max_parallel_model_calls" in data else None
        ),
        max_parallel_executions=(
            _int(data["max_parallel_executions"], 16)
            if "max_parallel_executions" in data
            else None
        ),
        max_artifact_bytes=(
            _int(data["max_artifact_bytes"], 100 * 1024 * 1024)
            if "max_artifact_bytes" in data
            else None
        ),
    )


