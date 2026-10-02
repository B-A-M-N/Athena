"""Non-filesystem producers supply canonical resource identities (item 6)."""

from __future__ import annotations

from athena.capabilities.git import _git_resource_keys
from athena.capabilities.memory import _memory_resource_keys
from athena.capabilities.research_contract import _research_resource_keys
from athena.capabilities.workflow import _workflow_resource_keys
from athena.capabilities.artifacts import _artifact_resource_keys
from athena.capabilities.execute import _execute_resource_keys
from athena.protocol.tasks import WorkspaceSpec


def _workspace():
    return WorkspaceSpec(id="w1", root="/workspace")


def test_git_resource_keys():
    keys = _git_resource_keys({"path": "src/main.py"}, _workspace())
    assert keys == ("/workspace/src/main.py",)


def test_memory_resource_keys():
    assert _memory_resource_keys({"scope": "project", "scope_id": "p1"}, _workspace()) == (
        "memory:project:p1",
    )
    assert _memory_resource_keys({}, _workspace()) == ("memory:workspace",)


def test_research_resource_keys():
    assert _research_resource_keys({"source_id": "src_1"}, _workspace()) == (
        "research:source:src_1",
    )
    keys = _research_resource_keys({"uri": "https://example.com"}, _workspace())
    assert keys and keys[0].startswith("research:uri:")


def test_workflow_resource_keys():
    assert _workflow_resource_keys({"run_id": "run_1"}, _workspace()) == ("workflow:run:run_1",)
    assert _workflow_resource_keys({"workflow_id": "wf_1"}, _workspace()) == ("workflow:def:wf_1",)


def test_artifact_resource_keys():
    assert _artifact_resource_keys({"ref": "artifact://x"}, _workspace()) == (
        "artifact:artifact://x",
    )


def test_execute_resource_keys():
    keys = _execute_resource_keys({"cwd": "sub"}, _workspace())
    assert keys == ("/workspace/sub",)
