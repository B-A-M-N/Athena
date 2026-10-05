"""Durable task authority survives a real restart boundary.

Parameterized across every WorkIntent so a new member cannot silently
skip persistence. Uses a file-backed SQLite database closed and reopened
between manager instances to prove the boundary crosses a process restart,
not just a new in-memory object on the same live connection.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from athena.protocol.evidence import (
    CompletionProofMode,
    EvidenceObligation,
    WorkIntent,
)
from athena.protocol.tasks import (
    MutationMode,
    SpeculationDepth,
    TaskExecutionPlan,
    TaskSpec,
    VerificationStrength,
    WorkClass,
)
from athena.state.database import Database
from athena.state.tasks import TaskStore
from athena.tasks.manager import TaskManager


_ALL_INTENTS = list(WorkIntent)


def _plan(intent: WorkIntent) -> TaskExecutionPlan:
    obligation = EvidenceObligation(
        allowed_kinds=frozenset({"mutation", "execution"}),
        required_resource_ids=("workspace:root",),
        causal_proof_required=intent is WorkIntent.MUTATION,
        external_receipt_required=intent is WorkIntent.EXTERNAL_ACTION,
        unsatisfiable=False,
        completion_proof_mode=(
            CompletionProofMode.STATE_OR_EVIDENCE
            if intent is WorkIntent.RESPONSE
            else CompletionProofMode.EVIDENCE_REQUIRED
        ),
    )
    return TaskExecutionPlan(
        work_class=WorkClass.COMPLEX_CODING,
        speculation_depth=SpeculationDepth.SINGLE_CANDIDATE,
        isolation_floor=MutationMode.SPECULATIVE,
        verification_floor=VerificationStrength.STRONG,
        evidence_obligation=obligation,
        work_intent=intent,
    )


@pytest.fixture
def db_path(tmp_path: Path):
    yield str(tmp_path / "authority.db")


@pytest.mark.parametrize("intent", _ALL_INTENTS, ids=[i.value for i in _ALL_INTENTS])
async def test_every_work_intent_survives_restart(db_path: str, intent: WorkIntent):
    plan = _plan(intent)
    spec = TaskSpec(
        id=f"authority-{intent.value}",
        objective=f"work requiring {intent.value} intent",
        execution_plan=plan,
        work_intent=intent,
    )

    db = Database(db_path)
    await db._ensure_ready()
    try:
        manager = TaskManager(task_store=TaskStore(db))
        await manager.create(spec)
    finally:
        await db.close()

    # Reopen: a real process restart closes the connection, drops WAL, and
    # re-reads the durable schema. A new TaskManager on the same live :memory:
    # connection would not prove this boundary.
    reopened = Database(db_path)
    await reopened._ensure_ready()
    try:
        restarted = TaskManager(task_store=TaskStore(reopened))
        durable = await restarted.get(spec.id)
        assert durable is not None
        assert durable.execution_plan == plan
        assert durable.work_intent is intent
        assert durable.execution_plan.evidence_obligation == plan.evidence_obligation
        assert (
            durable.execution_plan.evidence_obligation.completion_proof_mode
            is plan.evidence_obligation.completion_proof_mode
        )
        # Mutation isolation floor and verification floor survive exactly.
        assert durable.execution_plan.isolation_floor is plan.isolation_floor
        assert durable.execution_plan.verification_floor is plan.verification_floor

        acquired = await restarted.acquire_for_test_only(spec.id)
        assert acquired is not None
        assert acquired.execution_plan == plan
        assert acquired.work_intent is intent
    finally:
        await reopened.close()


async def test_mutation_task_cannot_complete_with_prose_alone():
    """A persisted mutation plan requires a causal mutation receipt; prose is
    not evidence, so the obligation is unsatisfiable by a summary alone."""
    from athena.protocol.evidence import EvidenceObligation

    obligation = EvidenceObligation(
        allowed_kinds=frozenset({"mutation"}),
        causal_proof_required=True,
        completion_proof_mode=CompletionProofMode.EVIDENCE_REQUIRED,
    )
    from athena.evidence_records import WorkEvidence

    prose_only = WorkEvidence(kind="response", capability_id="model")
    assert obligation.satisfied_by([prose_only]) is False

    with_mutation = WorkEvidence(
        kind="mutation", capability_id="fs", mutation_ref="mut-1", resources=("workspace:root",)
    )
    assert obligation.satisfied_by([with_mutation]) is True


async def test_external_action_task_requires_receipt():
    """An external-action plan requires a typed external receipt, not an
    execution or mutation receipt alone."""
    obligation = EvidenceObligation(
        allowed_kinds=frozenset({"external_action"}),
        external_receipt_required=True,
        completion_proof_mode=CompletionProofMode.EVIDENCE_REQUIRED,
    )
    from athena.evidence_records import WorkEvidence

    execution_only = WorkEvidence(kind="execution", capability_id="execute", causal_ref="x")
    assert obligation.satisfied_by([execution_only]) is False

    with_receipt = WorkEvidence(
        kind="external_action", capability_id="http", external_receipt="receipt-1"
    )
    assert obligation.satisfied_by([with_receipt]) is True
