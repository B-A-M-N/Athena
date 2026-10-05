from __future__ import annotations

from datetime import timedelta
from decimal import Decimal

import pytest

from athena.api.app import build_agent_request
from athena.kernel.lifecycle_decode import deserialize_task
from athena.protocol.task_codec import decode_criteria, decode_task_spec, encode_criteria, encode_task_spec
from athena.protocol.tasks import (
    AgentRequest,
    Criterion,
    EvidenceAuthority,
    ModelPolicy,
    MutationMode,
    VerificationSpec,
    VerificationType,
    WorkspaceSpec,
)
from athena.service.service import AthenaService
from athena.state.database import Database
from athena.state.sessions import SessionRepository
from athena.state.tasks import TaskStore


def _criterion() -> Criterion:
    return Criterion(
        id="acceptance-1",
        description="the generated artifact exists",
        verification=VerificationSpec(
            type=VerificationType.FILE,
            path="artifact.txt",
        ),
        required=True,
    )


def test_durable_criteria_round_trip_every_evidence_authority():
    for authority in EvidenceAuthority:
        criterion = Criterion(
            id="proof-provenance",
            description="typed authority survives persistence",
            verification=VerificationSpec(
                type=VerificationType.COMMAND,
                command="pytest -q",
                evidence_authority=authority,
            ),
        )
        encoded = encode_criteria((criterion,))
        decoded = decode_criteria(encoded, trusted_authority=True)
        assert decoded[0].verification is not None
        assert decoded[0].verification.evidence_authority is authority


def test_untrusted_criteria_cannot_self_elevate_privileged_authority():
    for privileged in (
        EvidenceAuthority.TRUSTED_ACCEPTANCE,
        EvidenceAuthority.SERVICE_DERIVED,
        EvidenceAuthority.EXTERNAL_EVIDENCE,
    ):
        criterion = Criterion(
            id="untrusted-proof",
            description="request authority is clamped",
            verification=VerificationSpec(
                type=VerificationType.COMMAND,
                command="pytest -q",
                evidence_authority=privileged,
            ),
        )
        decoded = decode_criteria(encode_criteria((criterion,)))
        assert decoded[0].verification is not None
        assert decoded[0].verification.evidence_authority is EvidenceAuthority.PROJECT_DERIVED


def test_untrusted_criteria_preserve_non_privileged_authority():
    for authority in (
        EvidenceAuthority.USER_DECLARED,
        EvidenceAuthority.PROJECT_DERIVED,
        EvidenceAuthority.OPERATOR_ASSERTION,
    ):
        criterion = Criterion(
            id=f"untrusted-{authority.value}",
            description="request provenance is preserved when safe",
            verification=VerificationSpec(
                type=VerificationType.COMMAND,
                command="pytest -q",
                evidence_authority=authority,
            ),
        )
        decoded = decode_criteria(encode_criteria((criterion,)))
        assert decoded[0].verification is not None
        assert decoded[0].verification.evidence_authority is authority


def test_http_boundary_exposes_typed_authority_fields():
    request = build_agent_request(
        {
            "prompt": "typed authority",
            "mutation_mode": "read_only",
            "acceptance_criteria": [
                {
                    "id": "acceptance-1",
                    "description": "the generated artifact exists",
                    "required": True,
                    "verification": {"type": "file", "path": "artifact.txt"},
                }
            ],
            "model_policy": {"min_quality_tier": "premium"},
        }
    )
    assert request.mutation_mode is MutationMode.READ_ONLY
    assert request.acceptance_criteria == (_criterion(),)
    assert request.model_policy is not None
    assert request.model_policy.min_quality_tier == "premium"


def test_http_boundary_exposes_full_capability_budget_and_deadline_fields():
    request = build_agent_request(
        {
            "prompt": "bounded task",
            "capability_policy": {
                "allow": ["fs"],
                "ask": ["git"],
                "deny": ["network"],
            },
            "resource_budget": {"max_agent_iterations": 7, "max_wall_time": 30},
            "deadline": "2030-01-01T00:00:00+00:00",
        }
    )
    assert request.capability_policy is not None
    assert request.capability_policy.allow == ("fs",)
    assert request.capability_policy.ask == ("git",)
    assert request.capability_policy.deny == ("network",)
    assert request.resource_budget is not None
    assert request.resource_budget.max_agent_iterations == 7
    assert request.resource_budget.max_wall_time == timedelta(seconds=30)
    assert request.deadline is not None


@pytest.mark.asyncio
async def test_typed_task_authority_round_trips_through_db_and_recovery(tmp_path):
    service = AthenaService.in_memory()
    workspace = WorkspaceSpec(
        id="typed-workspace",
        root=str(tmp_path),
        mutation_mode=MutationMode.READ_ONLY,
        delegate_mode="DETACHED",
        required_child=False,
    )
    model_policy = ModelPolicy(
        allowed=("local/model",),
        min_quality_tier="premium",
        max_cost_usd=Decimal("1.25"),
    )
    request = AgentRequest(
        prompt="typed authority",
        workspace=workspace,
        mutation_mode=MutationMode.READ_ONLY,
        acceptance_criteria=(_criterion(),),
        model_policy=model_policy,
    )
    spec = await service._build_task_spec(request, "typed-session")
    assert spec.workspace == workspace
    assert spec.acceptance_criteria == (_criterion(),)

    db = Database(str(tmp_path / "tasks.sqlite"))
    await db._ensure_ready()
    sessions = SessionRepository(db)
    await sessions.create("typed-session")
    tasks = TaskStore(db)
    await tasks.insert_task(
        spec.id,
        spec.session_id,
        spec.parent_task_id,
        spec.objective,
        acceptance_criteria=spec.acceptance_criteria,
        context_refs=spec.context_refs,
        workspace=spec.workspace,
        capability_policy=spec.capability_policy,
        model_policy=spec.model_policy,
        resource_budget=spec.resource_budget,
        deadline=spec.deadline,
        delivery=spec.delivery,
        metadata=dict(spec.metadata),
    )
    row = await tasks.get(spec.id)
    assert row is not None
    restored = deserialize_task(row)
    assert restored.workspace == workspace
    assert restored.acceptance_criteria == (_criterion(),)
    assert restored.model_policy == model_policy

    canonical = encode_task_spec(restored)
    decoded = decode_task_spec(canonical)
    assert decoded.workspace == workspace
    assert decoded.acceptance_criteria == (_criterion(),)
    assert decoded.model_policy == model_policy
    await db.close()
