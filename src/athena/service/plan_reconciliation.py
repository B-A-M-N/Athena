"""Monotonic reconciliation of a persisted execution plan with current floors.

Split out of :mod:`athena.service.task_intake` at a real ownership boundary:
intake owns building a ``TaskSpec``; this module owns the one question that
arises when a plan was persisted earlier -- what happens when the deterministic
admission rules have since changed?

The default answer is *never downgrade*. A trusted internal schedule snapshot
is admission authority, not a caller suggestion, so current safety rules may
strengthen a persisted plan but may never silently weaken it. Every field is
therefore merged by rank, taking the maximum:

The one bounded exception is a corrective downgrade of ``complex_coding`` to
``non_coding``. It is legal only when the persisted plan was recorded under an
older admission semantic version, the newer parser proves the earlier
classification false, and durable history proves no effect-bearing operation
has begun. Once reconciled, the current admission version is persisted.

* ``isolation_floor`` is the exception, and deliberately so -- ``SPECULATIVE``
  is the stronger floor, and a plan that only recorded ``DIRECT`` is raised to
  it, but a plan that already recorded ``SPECULATIVE`` is left alone.

``work_intent`` is not merged by rank. Absence is not a weak intent to be
upgraded: a plan persisted before the field existed carries no intent, and a
trusted spec is returned unchanged rather than acquiring a derived value it
never admitted.
"""

from __future__ import annotations


from dataclasses import replace

from athena.protocol.tasks import (
    MutationMode,
    TaskExecutionPlan,
    VerificationStrength,
    WorkClass as ProtocolWorkClass,
    SpeculationDepth as ProtocolSpeculationDepth,
)
from athena.protocol.evidence import WorkIntent
from athena.service.evidence_obligation import merge_evidence_obligations

__all__ = ["merge_plans_monotonic"]


PLAN_CLASS_RANK = {
    ProtocolWorkClass.NON_CODING: 0,
    ProtocolWorkClass.SIMPLE_EDIT: 1,
    ProtocolWorkClass.COMPLEX_CODING: 2,
}

PLAN_DEPTH_RANK = {
    ProtocolSpeculationDepth.NONE: 0,
    ProtocolSpeculationDepth.SINGLE_CANDIDATE: 1,
    ProtocolSpeculationDepth.MULTI_CANDIDATE: 2,
}

PLAN_VERIFICATION_RANK = {
    VerificationStrength.NONE: 0,
    VerificationStrength.STANDARD: 1,
    VerificationStrength.STRONG: 2,
}


def merge_plans_monotonic(
    persisted: TaskExecutionPlan,
    derived: TaskExecutionPlan,
    *,
    current_admission_version: int | None = None,
    has_effect_receipts: bool | None = None,
) -> TaskExecutionPlan:
    """Merge persisted plan and deterministic floor without downgrade.

    Default behavior never weakens a persisted plan. The one bounded corrective
    downgrade is legal only when the persisted plan was recorded under an older
    admission semantic version, the newer parser proves the earlier
    classification false, and durable history proves no effect-bearing
    operation has begun. P1-05: unknown receipt state (``None``) never
    authorizes downgrade; only an affirmative proven ``False`` does.
    """

    rank = {
        None: -1,
        WorkIntent.RESPONSE: 0,
        WorkIntent.OBSERVATION: 1,
        WorkIntent.ARTIFACT: 2,
        WorkIntent.EXECUTION: 3,
        WorkIntent.MUTATION: 4,
        WorkIntent.EXTERNAL_ACTION: 5,
    }
    # F1: corrective downgrade — when a newer admission interpretation proves
    # the old classification was a false positive AND no effect-bearing
    # receipts exist, the persisted plan may be corrected down.  This is
    # NOT the generic "may never downgrade" path; it is a bounded correction
    # for intent-parser false positives detected by the newer authority.
    persisted_version = int(getattr(persisted, "admission_intent_version", 0) or 0)
    newer_interpretation = (
        current_admission_version is not None
        and persisted_version < current_admission_version
    )
    if (
        newer_interpretation
        and has_effect_receipts is False
        and persisted.work_class.value == "complex_coding"
        and derived.work_class.value == "non_coding"
    ):
        assert current_admission_version is not None
        return replace(derived, admission_intent_version=current_admission_version)
    # A plan persisted before `work_intent` was recorded carries no intent at
    # all. Absence is not a weak intent to be upgraded: an explicitly trusted
    # spec is returned unchanged, so a plan that never recorded an intent keeps
    # not having one rather than acquiring a derived value it never admitted.
    if persisted.work_intent is None:
        work_intent = None
    elif persisted.work_intent is not WorkIntent.RESPONSE:
        work_intent = persisted.work_intent
    else:
        work_intent = derived.work_intent
    if work_intent is not None and rank[derived.work_intent] > rank[persisted.work_intent]:
        work_intent = derived.work_intent
    return TaskExecutionPlan(
        admission_intent_version=(
            current_admission_version if current_admission_version is not None else persisted_version
        ),
        work_class=max(
            (persisted.work_class, derived.work_class),
            key=lambda value: PLAN_CLASS_RANK[value],
        ),
        speculation_depth=max(
            (persisted.speculation_depth, derived.speculation_depth),
            key=lambda value: PLAN_DEPTH_RANK[value],
        ),
        isolation_floor=(
            persisted.isolation_floor
            if persisted.isolation_floor is MutationMode.SPECULATIVE
            else derived.isolation_floor
        ),
        verification_floor=max(
            (persisted.verification_floor, derived.verification_floor),
            key=lambda value: PLAN_VERIFICATION_RANK[value],
        ),
        evidence_obligation=merge_evidence_obligations(
            persisted.evidence_obligation, derived.evidence_obligation
        ),
        work_intent=work_intent,
    )
