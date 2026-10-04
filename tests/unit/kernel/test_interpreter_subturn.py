"""Interpreter subturns stay on the single inference path.

Extracted from `AgentKernel.interpreter_subturn` into
`athena.kernel.interpreter_subturn`. The properties pinned here are what stop
a subturn from becoming a second inference authority:

* it reuses the same RunState, so subturn spend is metered against the task;
* it routes under the interpreter role without mutating the parent turn's
  model policy;
* it compiles auxiliary context only;
* a cancelled subturn raises rather than burning a model call.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import pytest

from athena.kernel.interpreter_subturn import (
    INTERPRETER_ROLE,
    build_subturn_task,
    run_interpreter_subturn,
)
from athena.protocol.errors import RequestCancelled


@dataclass(frozen=True)
class _Policy:
    role: str = "primary"
    min_quality_tier: str = "balanced"


@dataclass(frozen=True)
class _Task:
    id: str = "task-1"
    objective: str = "fix the parser"
    model_policy: _Policy = _Policy()


class _Context:
    def __init__(self, *, cancelled=False):
        self.run_state = SimpleNamespace(task=_Task(), provider="fake-1")
        self._cancelled = cancelled

    def cancel_requested(self):
        return self._cancelled


class _Compiler:
    def __init__(self):
        self.calls: list = []

    async def compile_auxiliary(self, task, *, system, observation):
        self.calls.append((task, system, observation))
        return "COMPILED"


class _Kernel:
    def __init__(self):
        self.compiler = _Compiler()
        self.selected: list = []
        self.invoked: list = []

    _compiler = property(lambda self: self.compiler)

    async def _select_model(self, task, compiled):
        self.selected.append((task, compiled))
        return "SELECTION"

    async def _invoke(self, task, state, selection, compiled, *, inference_kind):
        self.invoked.append((task, state, selection, compiled, inference_kind))
        return "RESPONSE"


class TestSubturnTask:
    def test_the_subturn_routes_under_the_interpreter_role(self):
        assert build_subturn_task(_Task()).model_policy.role == INTERPRETER_ROLE

    def test_the_parent_task_is_not_mutated(self):
        parent = _Task()
        build_subturn_task(parent)
        assert parent.model_policy.role == "primary"

    def test_other_model_policy_fields_are_preserved(self):
        assert build_subturn_task(_Task()).model_policy.min_quality_tier == "balanced"


class TestRunSubturn:
    async def test_a_subturn_compiles_and_invokes_once(self):
        kernel, context = _Kernel(), _Context()
        out = await run_interpreter_subturn(
            kernel, context=context, system_prompt="s", user_prompt="o"
        )
        assert out == "RESPONSE"
        assert len(kernel.compiler.calls) == 1
        assert len(kernel.invoked) == 1

    async def test_the_subturn_reuses_the_run_state(self):
        kernel, context = _Kernel(), _Context()
        await run_interpreter_subturn(kernel, context=context, system_prompt="s", user_prompt="o")
        _task, state, *_ = kernel.invoked[0]
        assert state is context.run_state, "subturn must meter against the parent RunState"

    async def test_the_subturn_is_tagged_for_inspection(self):
        kernel, context = _Kernel(), _Context()
        await run_interpreter_subturn(kernel, context=context, system_prompt="s", user_prompt="o")
        assert kernel.invoked[0][-1] == "interpreter"

    async def test_only_the_observation_is_compiled(self):
        kernel, context = _Kernel(), _Context()
        await run_interpreter_subturn(
            kernel, context=context, system_prompt="interpret this", user_prompt="the observation"
        )
        _task, system, observation = kernel.compiler.calls[0]
        assert system == "interpret this"
        assert observation == "the observation"

    async def test_a_cancelled_subturn_raises_before_inference(self):
        kernel = _Kernel()
        with pytest.raises(RequestCancelled):
            await run_interpreter_subturn(
                kernel, context=_Context(cancelled=True), system_prompt="s", user_prompt="o"
            )
        assert kernel.compiler.calls == []
        assert kernel.invoked == []
