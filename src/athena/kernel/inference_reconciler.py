"""Durable reconciliation of one provider attempt's cost and usage evidence.

Split out of :class:`~athena.kernel.inference_broker.InferenceBroker` at a
real ownership boundary: the broker decides WHEN an attempt happens; this
module decides how a recovered receipt settles.

A receipt recovered after a crash may be missing the recorded actual cost, the
usage-row id, or the accounting marks.  Reconciliation is idempotent: it
reads what the receipt already proved and settles only the remainder.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal
from typing import Any

from athena.kernel.tokens import actual_model_cost
from athena.models.router import ModelSelection
from athena.models.tokens import ModelTokenEstimator
from athena.protocol.models import ModelRequest, ModelResponse
from athena.protocol.tasks import TaskSpec

__all__ = ["reconcile_receipt", "settled_actual_cost"]


def settled_actual_cost(
    receipt: Mapping[str, Any],
    *,
    selection: ModelSelection,
    response: ModelResponse,
    request: ModelRequest,
    estimator: ModelTokenEstimator,
) -> Decimal | None:
    """The cost a recovered receipt should settle at.

    Prefer the durably recorded cost.  A receipt written before cost
    persistence has none, so recover the provider-reported amount; otherwise
    the reservation would be released in full and the ledger would record no
    cost at all.
    """
    raw = receipt.get("actual_cost")
    if raw not in (None, ""):
        try:
            return Decimal(str(raw))
        except (TypeError, ValueError):
            return None
    return actual_model_cost(selection.info, response, request, estimator=estimator)


async def reconcile_receipt(
    broker: Any,
    task: TaskSpec,
    receipt: Mapping[str, Any],
    *,
    response: ModelResponse,
    request: ModelRequest,
    estimator: ModelTokenEstimator,
    selection: ModelSelection,
) -> None:
    """Finish durable budget/provider accounting before replay returns.

    Settles only what the receipt has not already proved, so repeating this
    after a restart neither double-charges nor silently skips the remainder.
    """
    if not str(receipt.get("attempt_id") or ""):
        return
    budget_done = broker.ports.budgets is None or bool(receipt.get("budget_accounted_at"))
    usage_done = broker.ports.provider_usage is None or bool(
        receipt.get("provider_usage_completed_at")
    )
    if budget_done and usage_done:
        return
    actual_cost = settled_actual_cost(
        receipt,
        selection=selection,
        response=response,
        request=request,
        estimator=estimator,
    )
    await broker._account_successful_attempt(
        task,
        request=request,
        response=response,
        receipt=receipt,
        selection=selection,
        estimator=estimator,
        reservation=not bool(receipt.get("budget_accounted_at")),
        # The recovered attempt already reserved its worst-case cost; release
        # exactly what the provider reported so the ledger keeps that cost.
        worst_cost=actual_cost,
        attempt_usage_id=str(receipt.get("provider_usage_id") or "") or None,
        attempt_started=0.0,
        role=str(receipt.get("role") or "primary"),
    )
