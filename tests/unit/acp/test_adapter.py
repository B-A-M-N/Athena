from __future__ import annotations

import pytest

from athena.acp.adapter import ACPAdapter, ACPRequest
from athena.protocol.errors import ModelProviderUnconfigured
from athena.protocol.tasks import ModelPolicy


class _TaskManager:
    def __init__(self) -> None:
        self.created = 0

    async def create(self, spec) -> None:
        self.created += 1
        return spec

    async def enqueue(self, task_id) -> None:
        del task_id


class _Sessions:
    def __init__(self) -> None:
        self.created = 0

    async def create(self, session_id, *, parent_id=None, metadata=None) -> None:
        del session_id, parent_id, metadata
        self.created += 1


@pytest.mark.asyncio
async def test_acp_admission_rejects_before_session_or_task_creation() -> None:
    tasks = _TaskManager()
    sessions = _Sessions()

    def reject(request) -> None:
        del request
        raise ModelProviderUnconfigured("No model provider is configured.")

    adapter = ACPAdapter(tasks, sessions, admission=reject)
    with pytest.raises(ModelProviderUnconfigured) as exc_info:
        await adapter.submit(ACPRequest(objective="hello"))

    assert exc_info.value.code == "model_provider_unconfigured"
    assert sessions.created == 0
    assert tasks.created == 0


@pytest.mark.asyncio
async def test_acp_admission_receives_decoded_model_policy_before_session() -> None:
    tasks = _TaskManager()
    sessions = _Sessions()
    observed = []

    async def admit(spec) -> None:
        observed.append(spec)
        assert isinstance(spec.model_policy, ModelPolicy)
        assert spec.model_policy.role == "judge"

    adapter = ACPAdapter(tasks, sessions, admission=admit)
    accepted = await adapter.submit(
        ACPRequest(
            objective="judge this",
            task_id="acp-policy-task",
            model_policy={"role": "judge", "allowed": ["reviewer"]},
        )
    )

    assert accepted.task_id == "acp-policy-task"
    assert len(observed) == 1
    assert sessions.created == 1
    assert tasks.created == 1


@pytest.mark.parametrize(
    ("athena_status", "expected_type", "expected_status"),
    [
        ("COMPLETE", "task.finished", "completed"),
        ("PARTIAL", "task.finished", "partial"),
        ("FAILED", "task.error", "failed"),
        ("CANCELLED", "task.error", "cancelled"),
        ("WAITING_APPROVAL", "task.message", None),
        ("WAITING_INPUT", "task.message", None),
        ("BLOCKED", "task.message", None),
        ("INTERRUPTED", "task.message", None),
        ("RECOVERY_REQUIRED", "task.message", None),
    ],
)
def test_acp_status_projection_is_typed(athena_status, expected_type, expected_status):
    """Every final and paused Athena status projects without a false completed."""
    from types import SimpleNamespace
    from athena.acp.adapter import ACPAdapter
    from athena.protocol.tasks import TaskStatus

    adapter = ACPAdapter(None, None)
    task = SimpleNamespace(id="t", metadata={})
    event = adapter.task_event_to_acp(task, TaskStatus(athena_status))
    assert event.type == expected_type
    assert event.payload.get("status") == expected_status
    if athena_status in {"FAILED", "CANCELLED"}:
        assert event.type == "task.error"
        assert event.payload["status"] != "completed"


@pytest.mark.parametrize(
    ("athena_event", "expected_type", "expected_status"),
    [
        ("TaskCompleted", "task.finished", "completed"),
        ("TaskPartial", "task.finished", "partial"),
        ("TaskFailed", "task.error", "failed"),
        ("TaskCancelled", "task.error", "cancelled"),
        ("ApprovalRequested", "task.message", None),
        ("TaskStateChanged", "task.message", None),
        ("TaskBlocked", "task.message", None),
        ("TaskInterrupted", "task.message", None),
        ("TaskRecoveryRequired", "task.message", None),
    ],
)
def test_acp_event_projection_is_typed(athena_event, expected_type, expected_status):
    """All canonical final/paused events project without a false completed."""
    from types import SimpleNamespace
    from athena.acp.adapter import _event_from_athena_event

    ev = SimpleNamespace(type=athena_event, payload={}, sequence=1)
    event = _event_from_athena_event(ev, "t")
    assert event.type == expected_type
    assert event.payload.get("status") == expected_status
    assert event.payload.get("athena_event") == athena_event
    if athena_event in {"TaskFailed", "TaskCancelled"}:
        assert event.type == "task.error"
        assert event.payload["status"] != "completed"
