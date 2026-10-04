"""Provider-attempt usage and budget reconciliation."""

from __future__ import annotations

import time
from decimal import Decimal
from typing import Any

from athena.kernel.tokens import (
    actual_model_cost as _actual_model_cost,
    bookkeeping_failure as _bookkeeping_failure,
    input_tokens_of as _input_tokens_of,
    output_tokens_of as _output_tokens_of,
)

__all__ = ["account_successful_attempt"]


def _usage_envelope(usage: Any) -> dict:
    """JSON-safe view of one provider usage record.

    ``UsageInfo.cost_usd`` is a :class:`~decimal.Decimal`, which ``json.dumps``
    refuses.  Serializing it verbatim raised inside ``record_completion`` and
    silently dropped every durable provider-usage row.  Keep the exact decimal
    value as a string rather than losing the row.
    """
    if usage is None:
        return {}
    envelope: dict[str, Any] = {}
    for key, value in vars(usage).items():
        if isinstance(value, Decimal):
            envelope[key] = str(value)
        elif isinstance(value, (str, int, float, bool)) or value is None:
            envelope[key] = value
        else:
            envelope[key] = str(value)
    return envelope


async def account_successful_attempt(
    broker: Any,
    task: Any,
    *,
    request: Any,
    response: Any,
    receipt: Any,
    selection: Any,
    estimator: Any,
    reservation: bool,
    worst_cost: Decimal | None,
    attempt_usage_id: str | None,
    attempt_started: float,
    role: str,
) -> Decimal | None:
    """Persist usage and budget accounting for one successful provider call."""
    actual_cost = _actual_model_cost(selection.info, response, request, estimator=estimator)
    response_store = broker.ports.responses
    if response_store is not None:
        await response_store.set_actual_usage(
            attempt_id=str(receipt["attempt_id"]),
            input_tokens=_input_tokens_of(response, request, estimator=estimator),
            output_tokens=_output_tokens_of(response),
            cost_usd=actual_cost,
        )
    if broker.ports.budgets is not None:
        # The reported actual cost is the ledger fact.  `reservation` only
        # controls how much of the outstanding worst-case estimate to
        # release, never whether the real cost is recorded.
        usage_cost = actual_cost
        await broker.ports.budgets.apply_model_accounting(
            task.id,
            str(receipt.get("attempt_id") or request.request_id),
            reserved=worst_cost if reservation and worst_cost is not None else Decimal("0"),
            input_tokens=_input_tokens_of(response, request, estimator=estimator),
            output_tokens=_output_tokens_of(response),
            actual_cost=usage_cost,
            reservation_id=str(receipt.get("attempt_id") or request.request_id),
        )
        await broker._fault_point("budget-charge")
        await broker._fault_point("budget-checkpoint")
        if response_store is not None:
            await response_store.mark_budget_accounted(attempt_id=str(receipt["attempt_id"]))
    usage_store = broker.ports.provider_usage
    if True and usage_store is not None and attempt_usage_id is None:
        # The attempt opened a provider call but crashed before persisting the
        # usage row id.  Reconciliation addresses the attempt deterministically,
        # so recover the row under that identity instead of leaving the
        # attempt permanently unreconciled.
        attempt_id = str(receipt.get("attempt_id") or request.request_id)
        attempt_usage_id = await usage_store.record_attempt(
            provider=selection.provider,
            model=selection.model,
            task_id=task.id,
            usage_id=attempt_id,
        )
        if response_store is not None:
            await response_store.set_provider_usage_id(
                attempt_id=str(receipt["attempt_id"]),
                provider_usage_id=attempt_usage_id,
            )
    if usage_store is not None and attempt_usage_id is not None:
        usage = response.usage
        # The route envelope is descriptive metadata, not the accounting fact.
        # A registry that cannot resolve the profile must not cost us the
        # durable token/cost row, so project it independently.
        try:
            inference_envelope = dict(broker._inference_metadata(selection))
        except Exception as exc:  # rationale: descriptive metadata is not accounting
            _bookkeeping_failure("inference route metadata", task, exc)
            inference_envelope = {"provider_profile_id": selection.provider}
        try:
            await usage_store.record_completion(
                attempt_usage_id,
                input_tokens=getattr(usage, "input_tokens", 0) if usage else 0,
                output_tokens=getattr(usage, "output_tokens", 0) if usage else 0,
                cost_usd=(str(actual_cost) if actual_cost is not None else None),
                metadata={
                    "inference": inference_envelope,
                    "usage": _usage_envelope(usage),
                    "role": role,
                    "state": "success",
                    "duration_ms": round((time.monotonic() - attempt_started) * 1000, 2),
                },
            )
        except Exception as exc:  # rationale: retain provider usage audit evidence
            _bookkeeping_failure("provider usage completion record", task, exc)
        if response_store is not None:
            await response_store.mark_provider_usage_completed(
                attempt_id=str(receipt["attempt_id"])
            )
        await broker._fault_point("usage-completion")
    if response_store is not None:
        await response_store.mark_accounting_applied(attempt_id=str(receipt["attempt_id"]))
    return actual_cost
