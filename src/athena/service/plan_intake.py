"""Typed execution-plan assembly at service admission."""

from __future__ import annotations

from typing import Any

from athena.protocol.evidence import EvidenceObligation
from athena.protocol.tasks import (
    MutationMode,
    TaskExecutionPlan,
    VerificationStrength,
)
from athena.protocol.admission_intent import ADMISSION_INTENT_VERSION
from athena.service.continuation_resolution import merge_obligations_monotonic
from athena.service.evidence_obligation import derive_evidence_obligation
from athena.service.work_classification import WorkClass

__all__ = ["build_admission_plan"]


def build_admission_plan(
    *,
    work_class: WorkClass,
    acceptance_criteria: tuple[Any, ...],
    work_intent: Any,
    isolation_floor: MutationMode,
    verification_floor: VerificationStrength,
    predecessor_obligation: EvidenceObligation | None,
    protocol_work_class: Any,
    protocol_depth: Any,
):
    derived = derive_evidence_obligation(
        work_class=work_class,
        acceptance_criteria=acceptance_criteria,
        work_intent=work_intent,
    )
    obligation = derived
    if predecessor_obligation is not None:
        obligation = merge_obligations_monotonic(derived, predecessor_obligation)
    return TaskExecutionPlan(
        admission_intent_version=ADMISSION_INTENT_VERSION,
        work_class=protocol_work_class,
        speculation_depth=protocol_depth,
        isolation_floor=isolation_floor,
        verification_floor=verification_floor,
        evidence_obligation=obligation,
        work_intent=work_intent,
    )
