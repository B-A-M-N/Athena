import pytest
from pathlib import Path

from athena.execution.environment_passport import build_environment_passport
from athena.protocol.tasks import NetworkPolicy, WorkspaceSpec
from athena.shadow.engine import BranchStatus, ShadowEngine


def test_passport_records_snapshot_lockfile_and_readonly_dependencies(tmp_path: Path):
    workspace = tmp_path / "candidate"
    environment = tmp_path / "venv"
    workspace.mkdir()
    environment.mkdir()
    (workspace / "requirements.txt").write_text("example==1\n", encoding="utf-8")
    spec = WorkspaceSpec(id="candidate", root=str(workspace), network_policy=NetworkPolicy.DENY)

    class _VerificationEnvironment:
        def identity(self):
            return {
                "environment_root": str(environment),
                "readonly_mounts": [str(environment)],
            }

    passport = build_environment_passport(
        spec,
        candidate_id="branch-1",
        snapshot_generation="source-1",
        verification_environment=_VerificationEnvironment(),
    )

    assert passport.available is True
    assert passport.snapshot_generation == "source-1"
    assert "requirements.txt" in passport.dependency_locks
    assert passport.dependency_environment["status"] == "available"
    assert passport.permitted_external_services == ()
    assert passport.fingerprint


async def test_locked_project_without_prepared_environment_is_unavailable(tmp_path: Path):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    (workspace / "pyproject.toml").write_text("[project]\nname='x'\n", encoding="utf-8")
    spec = WorkspaceSpec(id="candidate", root=str(workspace))

    class _Dispatcher:
        async def dispatch(self, *_args, **_kwargs):
            raise AssertionError("environment gate must run before dispatch")

    engine = ShadowEngine(dispatcher=_Dispatcher(), roots_parent=str(tmp_path / "shadows"))
    branch = await engine.open_branch(
        task_id="task-1",
        base_workspace=spec,
        proposal=[{"capability_id": "execute", "arguments": {"language": "shell", "code": "true"}}],
    )
    branch = await engine.execute_branch(branch, profile="autonomous")

    assert branch.status == BranchStatus.ENVIRONMENT_UNAVAILABLE
    assert branch.environment_passport is not None
    assert branch.environment_passport.dependency_environment["status"] == "unavailable"
    assert "locked dependency environment" in branch.environment_remediation
    assert branch.source_generation


async def test_git_proposal_without_candidate_git_metadata_is_environment_unavailable(
    tmp_path: Path,
):
    workspace = tmp_path / "candidate"
    workspace.mkdir()
    (workspace / "README.md").write_text("source\n", encoding="utf-8")
    spec = WorkspaceSpec(id="candidate", root=str(workspace))

    class _Dispatcher:
        async def dispatch(self, *_args, **_kwargs):
            raise AssertionError("environment gate must run before dispatch")

    engine = ShadowEngine(dispatcher=_Dispatcher(), roots_parent=str(tmp_path / "shadows"))
    branch = await engine.open_branch(
        task_id="task-git",
        base_workspace=spec,
        proposal=[{"capability_id": "git", "arguments": {"operation": "status"}}],
    )
    branch = await engine.execute_branch(branch, profile="autonomous")

    assert branch.status == BranchStatus.ENVIRONMENT_UNAVAILABLE
    assert branch.environment_passport.git_metadata_required is True
    assert branch.environment_passport.git_metadata_available is False
    assert "prepare candidate Git metadata" in branch.environment_remediation


def test_snapshot_clone_rejects_source_mutation_and_removes_partial_candidate(
    tmp_path, monkeypatch
):
    from athena.causal.checkpoint_worker import SnapshotInconsistentError, _clone_shadow

    source = tmp_path / "source"
    root = tmp_path / "shadows"
    source.mkdir()
    root.mkdir()
    (source / "a.txt").write_text("one\n", encoding="utf-8")
    (source / "b.txt").write_text("two\n", encoding="utf-8")

    import athena.workspace_manifest as workspace_manifest

    original_manifest = workspace_manifest.content_manifest
    manifest_calls = {"count": 0}

    def drifting_manifest(path):
        manifest_calls["count"] += 1
        record = original_manifest(path)
        if path == source:
            record = {**record, "drift.txt": "changed"}
        return record

    monkeypatch.setattr(workspace_manifest, "content_manifest", drifting_manifest)
    with pytest.raises(SnapshotInconsistentError):
        _clone_shadow(source, root, "branch-drift")
    assert not (root / "branch-drift").exists()
