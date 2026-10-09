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
async def test_ambiguous_continue_without_prior_action_fails_closed():
    """P1-03: a bare continuation with no action predecessor is not admitted."""
    from athena.service.continuation_resolution import ContinuationUnavailable

    service = AthenaService.in_memory()
    await service.start()
    session_id = "empty-lineage"

    request = AgentRequest(prompt="continue")
    with pytest.raises(ContinuationUnavailable):
        await service._build_task_spec(request, session_id)


@pytest.mark.asyncio
async def test_continuation_over_response_only_session_fails_closed():
    """P1-03: a session with only response-shaped work has no action referent."""
    from athena.service.continuation_resolution import ContinuationUnavailable

    service = AthenaService.in_memory()
    await service.start()
    session_id = "response-only-lineage"

    # Admit a response-shaped prior task.
    prior_request = AgentRequest(prompt="what is the capital of France")
    prior_spec = await service._build_task_spec(prior_request, session_id)
    await service._task_manager.create(prior_spec)

    continuation_request = AgentRequest(prompt="continue")
    with pytest.raises(ContinuationUnavailable):
        await service._build_task_spec(continuation_request, session_id)


@pytest.mark.asyncio
async def test_unrelated_session_task_is_not_continuation_target():
    """P1-03: a same-session requirement prevents cross-session inheritance."""
    from athena.service.continuation_resolution import ContinuationUnavailable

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
    # The unrelated session has no same-session action-shaped predecessor.
    # P1-03: the continuation must fail closed rather than silently derive
    # a different intent from nothing.
    with pytest.raises(ContinuationUnavailable):
        await service._build_task_spec(continuation_request, continuation_session)
