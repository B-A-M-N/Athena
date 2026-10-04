"""Token and cost bounds applied before one provider attempt.

Split out of :class:`~athena.kernel.inference_broker.InferenceBroker` at a
real ownership boundary: the broker decides WHEN to attempt inference; this
module decides whether the attempt fits the task's remaining budget.

Every bound fails closed.  An unbudgetable request is refused rather than
sent and discovered over budget afterwards.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace
from decimal import Decimal
from typing import Any

from athena.kernel.tokens import estimate_input_tokens, worst_case_cost
from athena.models.router import ModelSelection
from athena.models.tokens import ModelTokenEstimator
from athena.protocol.errors import TaskBudgetExceeded
from athena.protocol.models import ModelRequest
from athena.protocol.tasks import TaskSpec

__all__ = ["bound_request_to_budget"]


async def bound_request_to_budget(
    budgets: Any,
    task: TaskSpec,
    request: ModelRequest,
    *,
    selection: ModelSelection,
    estimator: ModelTokenEstimator,
) -> tuple[ModelRequest, Decimal | None, Mapping[str, Any] | None]:
    """Return the bounded request, its worst-case cost, and remaining budget.

    Raises :class:`TaskBudgetExceeded` when the attempt cannot be bounded
    safely.  With no budget authority there is nothing to bound against, so
    the request passes through unchanged.
    """
    if budgets is None:
        return request, None, None
    remaining = await budgets.remaining(task.id)
    input_estimate = estimate_input_tokens(request, estimator=estimator)
    input_remaining = remaining.get("input_tokens")
    if input_remaining is not None and input_estimate is None:
        raise TaskBudgetExceeded(
            "model tokenization cannot be bounded safely under hard input budget"
        )
    if (
        input_remaining is not None
        and input_estimate is not None
        and input_estimate > input_remaining
    ):
        raise TaskBudgetExceeded(
            f"model request needs about {input_estimate} input tokens but only "
            f"{input_remaining} remain"
        )
    output_remaining = remaining.get("output_tokens")
    if output_remaining is not None and output_remaining <= 0:
        raise TaskBudgetExceeded("model output-token budget exhausted before provider call")
    if output_remaining is not None:
        request = replace(
            request,
            max_tokens=(
                output_remaining
                if request.max_tokens is None
                else min(request.max_tokens, output_remaining)
            ),
        )
    worst_cost = (
        worst_case_cost(selection.info, request, estimator=estimator)
        if selection.info is not None
        else None
    )
    cost_remaining = remaining.get("cost_usd")
    if (
        worst_cost is not None
        and cost_remaining is not None
        and worst_cost > Decimal(str(cost_remaining))
    ):
        raise TaskBudgetExceeded(
            f"model worst-case cost {worst_cost} exceeds remaining {cost_remaining}"
        )
    return request, worst_cost, remaining
