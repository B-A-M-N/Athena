"""F3: changed_files must not fabricate changes in a clean Git repository."""

from __future__ import annotations

import subprocess

import pytest

from athena.capabilities.environment import WorkspaceCapability
from athena.protocol.capabilities import CapabilityRequest, CapabilityResultStatus
from athena.protocol.capabilities import InvocationContext
from athena.protocol.tasks import WorkspaceSpec


def _request(call_id="call-1"):
    return CapabilityRequest(
        capability_id="workspace",
        task_id="task-f3",
        call_id=call_id,
        arguments={"operation": "changed_files"},
    )


async def _invoke(capability, root, call_id="call-1"):
    return await capability.invoke(
        _request(call_id),
        context=InvocationContext(workspace=WorkspaceSpec(id="ws", root=root)),
    )


@pytest.fixture
def git_repo(tmp_path):
    subprocess.run(["git", "init", str(tmp_path)], capture_output=True, check=True)
    return tmp_path


@pytest.mark.asyncio
async def test_clean_git_repo_returns_empty_not_mtime_files(git_repo):
    """rc == 0 with empty output is authoritative clean (F3)."""
    # Make a tracked file, then touch it to update mtime without changing content.
    tracked = git_repo / "tracked.txt"
    tracked.write_text("clean")
    subprocess.run(["git", "-C", str(git_repo), "add", "tracked.txt"], capture_output=True, check=True)
    subprocess.run(
        ["git", "-C", str(git_repo), "commit", "-m", "initial", "tracked.txt"],
        capture_output=True, check=True,
    )
    tracked.write_text("clean")  # touch to update mtime
    capability = WorkspaceCapability()
    result = await _invoke(capability, str(git_repo))
    assert result.status is CapabilityResultStatus.OK
    assert result.output == ""
    assert result.metadata["source"] == "git"


@pytest.mark.asyncio
async def test_dirty_git_repo_reports_changed_files(git_repo):
    (git_repo / "new.txt").write_text("changed")
    capability = WorkspaceCapability()
    result = await _invoke(capability, str(git_repo))
    assert result.status is CapabilityResultStatus.OK
    assert "new.txt" in result.output
    assert result.metadata["source"] == "git"


@pytest.mark.asyncio
async def test_git_failure_returns_failed_not_mtime_fallback(git_repo, monkeypatch):
    """Git failure must not be converted into an mtime claim."""
    from athena.capabilities import environment as _facade

    def fake_run(cmd, **kwargs):
        return (1, "", "fatal: not a git repository")

    monkeypatch.setattr(_facade, "_run", fake_run)
    capability = WorkspaceCapability()
    result = await _invoke(capability, str(git_repo))
    assert result.status is CapabilityResultStatus.FAILED
    assert "git status failed" in (result.error or "")


@pytest.mark.asyncio
async def test_non_git_workspace_uses_mtime_heuristic(tmp_path):
    (tmp_path / "a.txt").write_text("a")
    capability = WorkspaceCapability()
    result = await _invoke(capability, str(tmp_path))
    assert result.status is CapabilityResultStatus.OK
    assert result.metadata["source"] == "mtime_heuristic"


@pytest.mark.asyncio
async def test_untracked_file_shows_in_dirty_repo(git_repo):
    """Untracked files are legitimate dirty-repo output."""
    tracked = git_repo / "tracked.txt"
    tracked.write_text("base")
    subprocess.run(["git", "-C", str(git_repo), "add", "tracked.txt"], capture_output=True, check=True)
    subprocess.run(["git", "-C", str(git_repo), "commit", "-m", "init"], capture_output=True, check=True)
    (git_repo / "untracked.txt").write_text("new")
    capability = WorkspaceCapability()
    result = await _invoke(capability, str(git_repo))
    assert result.status is CapabilityResultStatus.OK
    assert "untracked.txt" in result.output


@pytest.mark.asyncio
async def test_permission_failure_returns_failed_not_mtime(git_repo, monkeypatch):
    """Git permission failure must not become an mtime claim."""
    from athena.capabilities import environment as _facade
    def fake_run(cmd, **kwargs):
        return (128, "", "fatal: unable to read tree")
    monkeypatch.setattr(_facade, "_run", fake_run)
    capability = WorkspaceCapability()
    result = await _invoke(capability, str(git_repo))
    assert result.status is CapabilityResultStatus.FAILED
