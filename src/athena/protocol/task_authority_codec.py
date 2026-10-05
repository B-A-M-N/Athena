"""Canonical durable encoding for typed task authority fields."""

from __future__ import annotations

import json

from athena.protocol.evidence import EvidenceObligation, WorkIntent
from athena.protocol.tasks import TaskExecutionPlan

__all__ = [
    "encode_execution_plan",
    "encode_work_intent",
    "encode_evidence_obligation",
]


def encode_execution_plan(plan: TaskExecutionPlan | None) -> str | None:
    """Return the canonical durable JSON text for a typed execution plan."""
    if plan is None:
        return None
    return json.dumps(plan.to_record(), sort_keys=True)


def encode_work_intent(intent: WorkIntent | None) -> str | None:
    """Return the canonical durable value for a typed work intent."""
    if intent is None:
        return None
    return intent.value


def encode_evidence_obligation(obligation: EvidenceObligation) -> str:
    """Return the canonical durable JSON text for an evidence obligation."""
    return json.dumps(obligation.to_record(), sort_keys=True)
