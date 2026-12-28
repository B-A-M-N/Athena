"""Operator-facing provider-outcome disposition contract and view builder."""

from __future__ import annotations

from typing import Any

__all__ = [
    "PROVIDER_OUTCOME_CONTRACT",
    "build_provider_resolution_view",
]

PROVIDER_OUTCOME_CONTRACT: dict[str, dict[str, Any]] = {
    "confirmed_failed": {
        "attempt_status": "FAILED",
        "receipt_status": "FAILED",
        "reservation": "released",
        "actual_cost": "not_required",
        "task_transition": "RECOVERY_REQUIRED -> FAILED",
        "inference_retry": "no",
        "operator_revisable": False,
    },
    "retry_authorized": {
        "attempt_status": "UNKNOWN",
        "receipt_status": "FAILED",
        "reservation": "released",
        "actual_cost": "not_required",
        "task_transition": "RECOVERY_REQUIRED|INTERRUPTED -> RUNNING",
        "inference_retry": "one replacement attempt",
        "operator_revisable": False,
    },
    "confirmed_succeeded": {
        "attempt_status": "COMPLETED",
        "receipt_status": "FAILED",
        "reservation": "released after actual-cost accounting",
        "actual_cost": "required finite non-negative Decimal",
        "task_transition": "RECOVERY_REQUIRED -> FAILED",
        "inference_retry": "no",
        "operator_revisable": False,
    },
    "abandoned_with_liability": {
        "attempt_status": "ABANDONED",
        "receipt_status": "FAILED",
        "reservation": "retained until manual liability closeout",
        "actual_cost": "optional/unknown",
        "task_transition": "RECOVERY_REQUIRED -> FAILED",
        "inference_retry": "no",
        "operator_revisable": False,
    },
}


async def build_provider_resolution_view(
    resolved: dict[str, Any],
    *,
    ports: Any,
) -> dict[str, Any]:
    """Project a resolved provider outcome for operator consumption."""
    view = dict(resolved)
    resolution = str(view.get("provider_outcome_status") or "")
    recovery_action = (
        "retry_authorized"
        if resolution == "unknown"
        and view.get("retry_authorized_at")
        and view.get("reservation_released_at") is None
        else resolution
    )
    view["recovery_action"] = recovery_action
    if recovery_action in PROVIDER_OUTCOME_CONTRACT:
        view["disposition_contract"] = dict(PROVIDER_OUTCOME_CONTRACT[recovery_action])
    task_id = str(view.get("task_id") or "")
    tasks = ports.tasks()
    if tasks is not None and task_id:
        row = await tasks.get(task_id)
        view["task_status"] = row.get("status") if row is not None else None
    store = ports.response_store()
    if store is not None and task_id:
        view["liability_open"] = await store.has_unresolved_liability(task_id)
    view["accounted_amount"] = (
        view.get("actual_cost") if resolution == "confirmed_succeeded" else "0"
    )
    view["next_actions"] = (
        ["reconcile original provider outcome or explicitly close provider liability"]
        if resolution == "unknown" and view.get("reservation_released_at") is None
        else ["manually close provider liability"]
        if resolution == "abandoned_with_liability"
        else []
    )
    return view
