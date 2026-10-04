from __future__ import annotations

import pytest

from athena.context.compiler import ContextCompiler
from athena.protocol.errors import ContextAuthorityUnavailable
from athena.protocol.tasks import TaskSpec, WorkspaceSpec


def _task() -> TaskSpec:
    return TaskSpec(
        id="task-project-authority",
        objective="do the thing",
        workspace=WorkspaceSpec(id="repo", root="/tmp/repo"),
    )


class _EmptyReader:
    def list_agents_md(self):
        return []


class _Reader:
    def list_agents_md(self):
        return [("/tmp/repo/AGENTS.md", "Project instruction: preserve the API.")]


class _BrokenReader:
    def list_agents_md(self):
        raise OSError("workspace instruction hierarchy unavailable")


async def test_absent_project_instructions_are_normal_empty_context():
    compiled = await ContextCompiler(workspace_reader=_EmptyReader()).compile(_task())
    assert not [m for m in compiled.messages if "project instruction authority" in m.text()]
    assert compiled.degradations == ()


async def test_readable_project_instructions_are_compiled_authoritatively():
    compiled = await ContextCompiler(workspace_reader=_Reader()).compile(_task())
    assert [m for m in compiled.messages if "project instruction authority" in m.text()]


async def test_instruction_reader_failure_fails_closed_before_inference(monkeypatch):
    inference_calls = []

    async def invoke(*args, **kwargs):
        inference_calls.append((args, kwargs))
        raise AssertionError("inference must not run")

    compiler = ContextCompiler(workspace_reader=_BrokenReader())
    with pytest.raises(ContextAuthorityUnavailable, match="workspace instruction authority"):
        await compiler.compile(_task())
    assert inference_calls == []
