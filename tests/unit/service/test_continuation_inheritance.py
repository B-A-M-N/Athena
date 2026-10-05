"""Regression: referential continuations inherit the referenced work intent.

Before this contract, "go ahead" was coerced to OBSERVATION at intake. That
weakened the causal completion contract: an execution or mutation turn that a
follow-up message continued could COMPLETE from prose. The admission boundary
must resolve continuations against same-session prior action-shaped work and
merge the predecessor evidence obligation monotonically.
"""

from __future__ import annotations

import pytest

from athena.protocol.tasks import AgentRequest
from athena.service.service import AthenaService


@pytest.mark.asyncio
async def test_go_ahead_after_mutation_inherits_mutation_receipt():
    """"edit foo.py" then "go ahead" must require a mutation receipt."""
    service = AthenaService.in_memory()
    await service.start()
    session_id = "continuation-session"

    # First admitted action-shaped task establishes the lineage.
    prior_request = AgentRequest(prompt="edit foo.py to fix the bug")
    prior_spec = await service._build_task_spec(prior_request, session_id)
    assert prior_spec.work_intent is not None
    assert prior_spec.work_intent.value == "mutation"
    # Durably create the prior task so lineage lookup can find it.
    await service._task_manager.create(prior_spec)

    continuation_request = AgentRequest(prompt="go ahead")
    continuation_spec = await service._build_task_spec(continuation_request, session_id)
    assert continuation_spec.work_intent is not None
    assert continuation_spec.work_intent.value == "mutation"
    obligation = continuation_spec.execution_plan.evidence_obligation
    assert obligation is not None
    assert obligation.causal_proof_required
    assert "mutation" in obligation.allowed_kinds


@pytest.mark.asyncio
async def test_run_tests_then_yeah_inherits_execution_receipt():
    """"run the tests" then "yeah" must require an execution receipt."""
    service = AthenaService.in_memory()
    await service.start()
    session_id = "execution-lineage"

    prior_request = AgentRequest(prompt="run the tests")
    prior_spec = await service._build_task_spec(prior_request, session_id)
    assert prior_spec.work_intent is not None
    assert prior_spec.work_intent.value == "execution"
    await service._task_manager.create(prior_spec)

    continuation_request = AgentRequest(prompt="yeah")
    continuation_spec = await service._build_task_spec(continuation_request, session_id)
    assert continuation_spec.work_intent is not None
    assert continuation_spec.work_intent.value == "execution"
    obligation = continuation_spec.execution_plan.evidence_obligation
    assert obligation is not None
    assert obligation.causal_proof_required
    assert "execution" in obligation.allowed_kinds


@pytest.mark.asyncio
async def test_ambiguous_continue_without_prior_action_cannot_complete_from_observation():
    """A bare continuation with no prior action-shaped work fails closed."""
    service = AthenaService.in_memory()
    await service.start()
    session_id = "empty-lineage"

    request = AgentRequest(prompt="continue")
    spec = await service._build_task_spec(request, session_id)
    # No inherited action intent. OBSERVATION alone must not create a
    # satisfiable response-only contract for an action request.
    obligation = spec.execution_plan.evidence_obligation
    assert obligation is not None
    # OBSERVATION-derived obligation must still require evidence (not
    # response-only satisfiable).
    assert obligation.requires_evidence


@pytest.mark.asyncio
async def test_unrelated_session_task_is_not_continuation_target():
    """A same-session requirement prevents cross-session inheritance."""
    service = AthenaService.in_memory()
    await service.start()
    prior_session = "session-a"
    continuation_session = "session-b"

    prior_request = AgentRequest(prompt="edit bar.py to add logging")
    prior_spec = await service._build_task_spec(prior_request, prior_session)
    assert prior_spec.work_intent is not None
    assert prior_spec.work_intent.value == "mutation"
    await service._task_manager.create(prior_spec)

    continuation_request = AgentRequest(prompt="go ahead")
    continuation_spec = await service._build_task_spec(continuation_request, continuation_session)
    # The unrelated session task must NOT be inherited.
    assert continuation_spec.work_intent is not None
    assert continuation_spec.work_intent.value != "mutation"
