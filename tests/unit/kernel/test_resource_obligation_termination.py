"""Resource-bound EvidenceObligation satisfies termination (item 6)."""

from __future__ import annotations

from athena.evidence import WorkEvidence
from athena.protocol.evidence import EvidenceObligation
from athena.protocol.tasks import (
    MutationMode,
    SpeculationDepth,
    TaskExecutionPlan,
    VerificationStrength,
    WorkClass,
)


def test_resource_ids_satisfied_by_resolved_resources():
    obligation = EvidenceObligation(
        allowed_kinds=frozenset({"mutation"}),
        required_resource_ids=("file:///project/src/main.py",),
        causal_proof_required=True,
    )
    evidence = WorkEvidence(
        kind="mutation",
        capability_id="fs",
        operation="write",
        call_id="call_1",
        mutation_ref="mut_1",
        resources=("file:///project/src/main.py",),
    )
    assert obligation.satisfied_by([evidence])


def test_resource_ids_not_satisfied_by_wrong_resource():
    obligation = EvidenceObligation(
        allowed_kinds=frozenset({"mutation"}),
        required_resource_ids=("file:///project/src/main.py",),
        causal_proof_required=True,
    )
    evidence = WorkEvidence(
        kind="mutation",
        capability_id="fs",
        operation="write",
        call_id="call_1",
        mutation_ref="mut_1",
        resources=("file:///project/other.py",),
    )
    assert not obligation.satisfied_by([evidence])


def test_plan_obligation_overrides_objective_verbs():
    """A causal-proof obligation means verified criteria alone are insufficient."""
    from athena.kernel.termination import work_evidence_satisfies

    plan = TaskExecutionPlan(
        work_class=WorkClass.SIMPLE_EDIT,
        speculation_depth=SpeculationDepth.NONE,
        isolation_floor=MutationMode.DIRECT,
        verification_floor=VerificationStrength.STANDARD,
        evidence_obligation=EvidenceObligation(causal_proof_required=True),
    )
    task = type("Task", (), {
        "objective": "just look at the file",  # observation verb
        "execution_plan": plan,
    })()
    # Verified criteria alone are NOT sufficient when causal proof is required.
    result = work_evidence_satisfies([], task=task, completion_mode="observable_work_required")
    assert not result
