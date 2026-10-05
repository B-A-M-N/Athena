"""Durable row -> TaskSpec deserialization (BHV-026)."""

from __future__ import annotations

from typing import Any

from athena.protocol.task_codec import (
    decode_budget as _decode_budget_canonical,
    decode_capability_policy as _decode_capability_policy_canonical,
    decode_context_refs as _decode_context_refs_canonical,
    decode_criteria as _decode_criteria_canonical,
    decode_delivery as _decode_delivery_canonical,
    decode_model_policy as _decode_model_policy_canonical,
    decode_task_spec,
    decode_workspace as _decode_workspace_canonical,
)
from athena.protocol.tasks import (
    CapabilityPolicy,
    ContextRef,
    Criterion,
    DeliverySpec,
    ModelPolicy,
    ResourceBudget,
    TaskSpec,
    WorkspaceSpec,
)

__all__ = [
    "deserialize_task",
]

def deserialize_task(row: dict[str, Any]) -> TaskSpec:
    """Rebuild a ``TaskSpec`` from a ``TaskStore.get`` row."""
    return decode_task_spec(row, status=row.get("status"))


def _decode_criteria(raw: Any) -> tuple[Criterion, ...]:
    return _decode_criteria_canonical(raw, trusted_authority=True)


def _decode_context_refs(raw: Any) -> tuple[ContextRef, ...]:
    return _decode_context_refs_canonical(raw)


def _decode_workspace(raw: Any) -> WorkspaceSpec | None:
    return _decode_workspace_canonical(raw)


def _decode_capability_policy(raw: Any) -> CapabilityPolicy:
    return _decode_capability_policy_canonical(raw)


def _decode_model_policy(raw: Any) -> ModelPolicy:
    return _decode_model_policy_canonical(raw)


def _decode_budget(raw: Any) -> ResourceBudget:
    return _decode_budget_canonical(raw)


def _decode_delivery(raw: Any) -> DeliverySpec | None:
    return _decode_delivery_canonical(raw)


def _opt_int(value: Any) -> int | None:
    if value is None:
        return None
    return int(value)
