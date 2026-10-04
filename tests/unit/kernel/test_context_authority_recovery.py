from __future__ import annotations

from types import SimpleNamespace

import pytest

from athena.kernel.reasoning_loop import ReasoningLoop
from athena.protocol.errors import ContextAuthorityUnavailable
from athena.protocol.tasks import ResourceBudget, TaskStatus


@pytest.mark.asyncio
async def test_workspace_instruction_failure_requires_recovery_before_inference():
    inference_calls = []

    async def invoke(*args, **kwargs):
        inference_calls.append((args, kwargs))
        raise AssertionError("inference must not run")

    async def compile(task, *, context_window=None):
        raise ContextAuthorityUnavailable("workspace instruction authority unavailable")

    finalizations = []

    async def finalize(task, state, status, summary, **kwargs):
        finalizations.append((status, summary))
        return SimpleNamespace(status=status, summary=summary)

    async def resume_paused_entry(task, state):
        return None

    async def lifecycle_assert_runnable(task):
        return None

    async def refresh_runtime_budget(task, state):
        return None

    def deadline_passed(task):
        return False

    async def resume_durable_continuation(task):
        return None

    async def emit(event, payload, task):
        return None

    kernel = SimpleNamespace(
        _resume_paused_entry=resume_paused_entry,
        _lifecycle=SimpleNamespace(assert_runnable=lifecycle_assert_runnable),
        _refresh_runtime_budget=refresh_runtime_budget,
        _budgets=None,
        _deadline_passed=deadline_passed,
        _resume_durable_continuation=resume_durable_continuation,
        _apply_pending_steering=None,
        _compile=compile,
        _finalize=finalize,
        _emit=emit,
    )

    async def apply_pending_steering(task):
        return None

    kernel._apply_pending_steering = apply_pending_steering
    loop = ReasoningLoop(kernel)  # type: ignore[arg-type]
    result = await loop.run(
        SimpleNamespace(id="task-authority", resource_budget=ResourceBudget()),
        SimpleNamespace(iterations=0, substantive_strain=None, work_evidence=[]),
    )

    assert result.status is TaskStatus.RECOVERY_REQUIRED
    assert "workspace instruction authority unavailable" in result.summary
    assert inference_calls == []
