"""Required-delivery outcome-claim settlement.

Extracted from :mod:`athena.delivery.manager` at the claim-settlement
boundary: the manager records the delivery receipt; this module owns the
PENDING->VERIFIED promotion of the delivery outcome claim. Separating the
two ensures event-log unavailability never blocks authoritative settlement.
"""

from __future__ import annotations

import logging

from athena.protocol.tasks import TaskResult, TaskSpec

_logger = logging.getLogger("athena.delivery")


async def settle_required_delivery_claim(
    task: TaskSpec, result: TaskResult, outcome: object, *, store: object
) -> None:
    """Settle the required-delivery outcome claim from receipt evidence.

    P0: successful delivery promotes the pending delivery claim to VERIFIED.
    Failure keeps it pending so a retry/reconciliation can still settle it
    without rerunning the task. This must be callable regardless of whether
    event-log projection succeeded.
    """
    delivery_mode = getattr(getattr(task, "delivery", None), "mode", None)
    if str(getattr(delivery_mode, "value", delivery_mode)) != "REQUIRED_OUTCOME":
        return
    if not getattr(outcome, "ok", False):
        return
    if store is None:
        return
    claim_id = f"claim_delivery:{result.task_id}"
    try:
        verify = getattr(store, "verify_outcome_claim", None)
        if callable(verify):
            await verify(
                claim_id,
                observation={
                    "ok": True,
                    "predicate": f"delivery_outcome:{result.task_id}",
                    "delivery_status": getattr(outcome, "status", None),
                    "observer": "delivery_settlement",
                },
            )
    except Exception as exc:  # noqa: BLE001 - settlement is bookkeeping
        _logger.warning(
            "required-delivery claim for task %s could not be settled: %s",
            result.task_id,
            exc,
        )


__all__ = ["settle_required_delivery_claim"]
