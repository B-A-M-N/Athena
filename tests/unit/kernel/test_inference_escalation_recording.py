from __future__ import annotations

from types import SimpleNamespace

import pytest

from athena.kernel.inference_broker import InferenceBroker
from athena.kernel.inference_ports import InferencePorts
from athena.models.router import ModelSelection
from athena.protocol.context import SubstantiveStrain
from athena.protocol.models import ModelInfo
from athena.protocol.tasks import ModelPolicy, TaskSpec


class _Router:
    async def select(self, *, policy, requirements, exclude):
        return ModelSelection(
            provider="provider",
            model="strong-model",
            info=ModelInfo(id="strong-model", provider="provider"),
        )


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("state_data", "expected_reason"),
    [
        (
            {"tool_correction_counts": {"tool": 2}, "substantive_strain": SubstantiveStrain()},
            "tool_correction_strain",
        ),
        (
            {"substantive_strain": SubstantiveStrain(repeated_failures=2)},
            "substantive_execution_strain",
        ),
    ],
)
async def test_select_model_records_escalation_once(state_data, expected_reason):
    events: list[tuple] = []

    class _Events:
        """Canonical events port: the broker emits through append_event."""

        async def append_event(self, type_, payload, *, task_id=None, session_id=None):
            events.append((type_, payload, task_id))

    ports = InferencePorts(router=_Router(), events=_Events())
    state = SimpleNamespace(model_escalation=None, **state_data)
    task = TaskSpec(id="task-escalation", objective="objective")
    compiled = SimpleNamespace(requirements=SimpleNamespace(required_capabilities=frozenset()))
    selection = await InferenceBroker(ports)._select_model(task, compiled, state=state)

    assert selection.model == "strong-model"
    assert state.model_escalation["reason"] == expected_reason
    assert state.model_escalation["provider"] == "provider"
    assert state.model_escalation["model"] == "strong-model"
    assert state.model_escalation["from_floor"] is None
    assert state.model_escalation["to_floor"] != state.model_escalation["from_floor"]
    assert len(events) == 1
    event_type, event_payload, emitted_task_id = events[0]
    assert event_type == "ModelEscalationSelected"
    assert emitted_task_id == task.id
    assert event_payload["reason"] == expected_reason
    assert event_payload["from_floor"] is None


@pytest.mark.asyncio
async def test_select_model_does_not_record_escalation_at_zero_strain():
    """No escalation event and no floor change without substantive strain."""
    events: list[tuple] = []

    class _Events:
        async def append_event(self, type_, payload, *, task_id=None, session_id=None):
            events.append((type_, payload, task_id))

    ports = InferencePorts(router=_Router(), events=_Events())
    state = SimpleNamespace(
        model_escalation=None,
        tool_correction_counts={},
        substantive_strain=SubstantiveStrain(),
    )
    task = TaskSpec(
        id="task-no-escalation",
        objective="objective",
        model_policy=ModelPolicy(min_quality_tier="balanced"),
    )
    compiled = SimpleNamespace(requirements=SimpleNamespace(required_capabilities=frozenset()))
    selection = await InferenceBroker(ports)._select_model(task, compiled, state=state)

    assert selection.model == "strong-model"
    assert state.model_escalation is None
    assert events == []
