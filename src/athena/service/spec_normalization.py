"""Service-owned normalization for pre-built task specs.

Transport may decode provisional protocol objects; admission authority stays
with the service. This boundary computes the deterministic safety floors and
monotonic merge for a pre-built TaskSpec.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any

from athena.protocol.tasks import (
    MutationMode,
    SpeculationDepth as ProtocolSpeculationDepth,
    TaskExecutionPlan,
    VerificationStrength,
    WorkClass as ProtocolWorkClass,
)
from athena.service.evidence_obligation import derive_evidence_obligation
from athena.service.plan_reconciliation import merge_plans_monotonic
from athena.service.work_classification import WorkClass

__all__ = ["normalize_prebuilt_spec"]


def normalize_prebuilt_spec(
    spec: Any,
    *,
    trusted: bool = False,
    has_committed_effect_receipts: bool | None = None,
) -> Any:
    """Apply service-owned work classification to an already-built spec."""
    from athena.service.task_intake import _work_intent_for
    from athena.service.work_classification import decide_speculation
    from athena.protocol.admission_intent import ADMISSION_INTENT_VERSION

    decision = decide_speculation(spec.objective)
    metadata = dict(spec.metadata or {})
    workspace = spec.workspace
    work_intent = spec.work_intent or _work_intent_for(spec.objective)
    from athena.service.task_admission_floor import admitted_mutation_mode as _adm

    floor = _adm(decision.work_class, workspace.mutation_mode if workspace else None)
    derived_floor = TaskExecutionPlan(
        work_class=ProtocolWorkClass(decision.work_class.value),
        speculation_depth=ProtocolSpeculationDepth(decision.depth.value),
        isolation_floor=floor,
        verification_floor=(
            VerificationStrength.STRONG
            if decision.work_class is WorkClass.COMPLEX_CODING
            else VerificationStrength.NONE
        ),
        evidence_obligation=derive_evidence_obligation(
            work_class=decision.work_class,
            acceptance_criteria=spec.acceptance_criteria,
            work_intent=work_intent,
        ),
        work_intent=work_intent,
    )
    current_plan = replace(derived_floor, work_intent=work_intent)
    if trusted and spec.execution_plan is not None:
        execution_plan = merge_plans_monotonic(
            spec.execution_plan,
            current_plan,
            current_admission_version=ADMISSION_INTENT_VERSION,
            has_effect_receipts=bool(has_committed_effect_receipts),
        )
        metadata["_athena_work_class"] = execution_plan.work_class.value
        metadata["_athena_speculation_depth"] = execution_plan.speculation_depth.value
        if (
            execution_plan.work_class is ProtocolWorkClass.COMPLEX_CODING
            and workspace is not None
            and workspace.mutation_mode is MutationMode.DIRECT
        ):
            workspace = replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
        return replace(
            spec,
            workspace=workspace,
            metadata=metadata,
            execution_plan=execution_plan,
            work_intent=execution_plan.work_intent or work_intent,
        )
    metadata["_athena_work_class"] = decision.work_class.value
    metadata["_athena_speculation_depth"] = decision.depth.value
    if (
        decision.work_class is WorkClass.COMPLEX_CODING
        and workspace is not None
        and workspace.mutation_mode is MutationMode.DIRECT
    ):
        workspace = replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
    execution_plan = replace(current_plan, admission_intent_version=ADMISSION_INTENT_VERSION)
    return replace(
        spec,
        workspace=workspace,
        metadata=metadata,
        execution_plan=execution_plan,
        work_intent=execution_plan.work_intent,
    )


def _has_effect_receipts(spec: Any) -> bool:
    """Compatibility alias retained for direct synchronous callers."""
    # Intent is not history. Durable stores must prove committed effects;
    # without such evidence, corrective downgrade is conservatively denied.
    return True
