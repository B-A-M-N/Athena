from __future__ import annotations

from types import SimpleNamespace

import pytest

from athena.capabilities.dispatch_mechanisms import EvaluatedCallPolicy, PolicyGate
from athena.capabilities.dispatcher import CapabilityDispatcher
from athena.capabilities.registry import CapabilityRegistry
from athena.policy.engine import PolicyEngine
from athena.protocol.capabilities import (
    CapabilityDescriptor,
    CapabilityRequest,
    CapabilityRequestOrigin,
    CapabilityResult,
    CapabilityResultStatus,
    EffectClass,
)
from athena.protocol.errors import ConfigurationError
from athena.protocol.policy import PolicyDecision, PolicyVerdict
from athena.protocol.tasks import WorkspaceSpec


class _CountingPolicy:
    revision = "policy-revision-7"

    def __init__(self):
        self.evaluations = 0

    def evaluate(self, request, *, autonomy=None):
        self.evaluations += 1
        return PolicyDecision(
            PolicyVerdict.ASK if self.evaluations == 1 else PolicyVerdict.ALLOW,
            f"evaluation-{self.evaluations}",
            matched_rule=f"rule-{self.evaluations}",
        )


class _Descriptor:
    def resolve_resources(self):
        return frozenset()

    def resolve_external_effect_contract(self, arguments):
        return None


class _Executor:
    descriptor = CapabilityDescriptor(
        id="example",
        description="example",
        input_schema={"allow_extra": True},
        effects=frozenset({EffectClass.READ_LOCAL}),
    )

    async def invoke(self, request, *, output_accumulator=None, context=None):
        return CapabilityResult(
            request.call_id,
            request.capability_id,
            CapabilityResultStatus.OK,
            output="executed",
        )


def _request():
    return CapabilityRequest(
        arguments={},
        capability_id="example",
        task_id="task-policy-once",
        call_id="call-policy-once",
        origin=CapabilityRequestOrigin.MODEL,
    )


def _workspace(tmp_path):
    return WorkspaceSpec(id="workspace", root=str(tmp_path))


@pytest.mark.asyncio
async def test_ask_dispatch_evaluates_policy_once_and_uses_one_decision(tmp_path):
    policy = _CountingPolicy()
    registry = CapabilityRegistry()
    registry.register(_Executor())
    dispatcher = CapabilityDispatcher(registry, policy)  # type: ignore[arg-type]
    evaluator_calls = 0
    original = dispatcher._evaluate_call_policy

    async def counting_evaluate(*args, **kwargs):
        nonlocal evaluator_calls
        evaluator_calls += 1
        return await original(*args, **kwargs)

    dispatcher._evaluate_call_policy = counting_evaluate
    suspended = await dispatcher.dispatch(_request(), workspace=_workspace(tmp_path))
    assert isinstance(suspended, SimpleNamespace) is False
    assert suspended.decision is not None
    assert suspended.decision.decision is PolicyVerdict.ASK
    assert suspended.decision.reason == "evaluation-1"
    assert suspended.decision.matched_rule == "rule-1"
    assert evaluator_calls == 1
    assert policy.evaluations == 1


@pytest.mark.asyncio
async def test_ask_path_does_not_reevaluate_policy(tmp_path):
    decision = PolicyDecision(PolicyVerdict.ASK, "exact ask decision", matched_rule="ask")
    evaluated = EvaluatedCallPolicy(
        decision=decision,
        verdict=PolicyVerdict.ASK,
        reason=decision.reason,
        effective_effects=frozenset(),
    )
    events = []

    async def emit(event_type, payload, task_id, causal_id=None):
        events.append((event_type, payload, task_id, causal_id))

    policy = _CountingPolicy()
    dispatcher = SimpleNamespace(
        policy=policy,
        _principal=SimpleNamespace(kind="agent", id="athena"),
        _emit=emit,
        _resume_expiry={},
        _suspended={},
    )
    gate = PolicyGate(dispatcher)  # type: ignore[arg-type]

    async def fake_park(request, *, decision, **kwargs):
        assert decision is decision
        return "approval-1"

    gate._park_for_approval = fake_park  # type: ignore[method-assign]
    request = _request()
    suspended = await gate._ask_path(
        request=request,
        workspace=_workspace(tmp_path),
        executor=_Executor(),
        effects=(EffectClass.READ_LOCAL,),
        evaluated=evaluated,
        profile=None,
        receipt=None,
        directives=None,
        provenance=None,
    )

    assert suspended.decision is decision
    assert suspended.approval_id == "approval-1"
    assert policy.evaluations == 0
    assert events == [
        (
            "ApprovalRequested",
            {
                "call_id": request.call_id,
                "capability_id": request.capability_id,
                "task_id": request.task_id,
                "approval_id": "approval-1",
            },
            request.task_id,
            request.call_id,
        )
    ]


@pytest.mark.asyncio
async def test_approval_metadata_requires_public_policy_revision():
    policy = PolicyEngine(policy_revision="revision-7")
    assert policy.revision == "revision-7"

    class _NoRevision:
        approvals = policy.approvals

    gate = PolicyGate(SimpleNamespace(policy=_NoRevision()))  # type: ignore[arg-type]
    with pytest.raises(ConfigurationError, match="replay-safe revision"):
        gate._policy_revision()
