"""Audit items 1-2: protocol owns message text and inference owns escalation."""

from __future__ import annotations

import pathlib
from datetime import datetime, timezone
from types import SimpleNamespace

from athena.kernel.context_support import ContextSupport
from athena.kernel.inference_broker import FALLBACK_ATTEMPTS as BROKER_FALLBACK_ATTEMPTS
from athena.kernel.inference_policy import (
    ESCALATION_STEP,
    FALLBACK_ATTEMPTS,
    escalated_quality_floor,
)
from athena.protocol.messages import (
    CapabilityCallBlock,
    CapabilityResultBlock,
    Message,
    Provenance,
    Role,
    SourceType,
)
from athena.protocol.tasks import ModelPolicy


def _message(blocks):
    return Message(
        id="m1",
        role=Role.CAPABILITY,
        blocks=blocks,
        created_at=datetime.now(timezone.utc),
        provenance=Provenance(source_type=SourceType.RUNTIME),
    )


def test_capability_blocks_survive_native_message_text_without_wrappers():
    result = CapabilityResultBlock(
        call_id="result-1",
        capability_id="files",
        ok=True,
        output="x",
        error=None,
    )
    call = CapabilityCallBlock(
        call_id="call-1",
        capability_id="files",
        arguments={"path": "x"},
    )
    message = _message((call, result))

    assert message.text() == "capability_call:call-1\nx"
    assert message.conversation_text() == "capability_call:call-1\nx"


async def test_context_support_passes_capability_transcript_through():
    result = CapabilityResultBlock(
        call_id="result-1",
        capability_id="files",
        output="stored result",
    )
    call = CapabilityCallBlock(call_id="call-1", capability_id="files", arguments={})
    recent = [_message((call, result))]
    seen = {}

    async def list_recent_session_messages(_session_id, _task_id=None):
        return recent

    async def compile(_task, *, recent_messages, **_kwargs):
        seen["messages"] = recent_messages
        return SimpleNamespace(
            strategy=SimpleNamespace(
                to_dict=lambda: {},
                missing_affordance=None,
                route=None,
                capability_needs=(),
                discovery_gaps=(),
                activation_decisions=(),
            ),
            strategy_selection_record=None,
            degradations=(),
            selected_skill_versions=(),
            skill_selection_records=(),
        )

    async def emit(*args, **kwargs):
        return None

    support = ContextSupport(
        compiler=SimpleNamespace(compile=compile),
        messages=SimpleNamespace(list_recent_session_messages=list_recent_session_messages),
        runs={},
        emit=emit,
        recovery_hint=lambda _state: {},
        generated_recovery_hint=lambda _state: {},
    )
    await support.compile(SimpleNamespace(id="task", session_id="session", metadata=None, workspace=None))

    assert seen["messages"] == recent
    assert seen["messages"][0].text() == "capability_call:call-1\nstored result"


def test_escalation_policy_implementation_lives_only_in_inference_policy():
    policy = ModelPolicy()
    assert escalated_quality_floor(policy, None) is policy
    assert FALLBACK_ATTEMPTS == BROKER_FALLBACK_ATTEMPTS == 8
    assert ESCALATION_STEP == 1

    kernel_path = pathlib.Path("src/athena/kernel/kernel.py").read_text()
    assert "def _escalated_quality_floor" not in kernel_path
    assert "_ESCALATION_STEP" not in kernel_path
    assert "_FALLBACK_ATTEMPTS" not in kernel_path
