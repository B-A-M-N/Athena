"""Tiered Fusion→Synthesis materialization (item 9)."""

from __future__ import annotations

from athena.fusion.branch_synthesis import BranchSynthesisMechanism
from athena.protocol.fusion import SynthesisFromBranchRequest


class _FakeWorkflow:
    def __init__(self, workflow_id: str, name: str):
        self.id = workflow_id
        self.name = name


class _FakeWorkflowStore:
    def __init__(self, workflows=()):
        self.workflows = list(workflows)
        self.saved = []

    def list(self):
        return self.workflows

    async def save(self, workflow):
        self.saved.append(workflow)


class _FakeWorkspace:
    def __init__(self, root):
        self.root = root


class _FakeBranch:
    def __init__(self, *, proposal=(), verification=(), certificate=None, tmp_dir=None):
        self.id = "branch_1"
        self.task_id = "task_1"
        self.proposal = list(proposal)
        self.verification = list(verification)
        self.verification_certificate = certificate or {}
        self.shadow_workspace = _FakeWorkspace(str(tmp_dir)) if tmp_dir else None


class _FakeShadow:
    def __init__(self, branch):
        self._branch = branch

    def get_branch(self, branch_id):
        return self._branch if branch_id == self._branch.id else None

    async def workspace_fingerprint(self, root):
        return "fp_" + root.replace("/", "_")


def _request():
    return SynthesisFromBranchRequest(
        branch_id="branch_1",
        task_id="task_1",
    )


async def test_tier1_reuses_equivalent_workflow(tmp_path):
    from athena.fusion.branch_synthesis import _workflow_fingerprint

    fingerprint = _workflow_fingerprint([{"capability_id": "fs", "arguments": {}}])
    existing = _FakeWorkflow("wf_1", "fusion_branch_" + fingerprint[:16])
    store = _FakeWorkflowStore([existing])
    branch = _FakeBranch(
        proposal=[{"capability_id": "fs", "arguments": {}}],
        verification=[{"status": "verified"}],
        tmp_dir=tmp_path,
    )
    branch.verification_certificate = {
        "certificate_hash": "abc",
        "task_id": "task_1",
        "branch_id": "branch_1",
    }
    mech = BranchSynthesisMechanism(shadow=_FakeShadow(branch), workflow_store=store)
    result = await mech.run(_request())
    assert result["materialization_tier"] == "reuse"
    assert result["workflow_id"] == "wf_1"
    assert result["admitted"] is True


async def test_tier2_creates_deterministic_workflow(tmp_path):
    store = _FakeWorkflowStore()
    branch = _FakeBranch(
        proposal=[{"capability_id": "fs", "arguments": {"path": "/x"}}],
        verification=[{"status": "verified"}],
        tmp_dir=tmp_path,
    )
    branch.verification_certificate = {
        "certificate_hash": "abc",
        "task_id": "task_1",
        "branch_id": "branch_1",
    }
    mech = BranchSynthesisMechanism(shadow=_FakeShadow(branch), workflow_store=store)
    result = await mech.run(_request())
    assert result["materialization_tier"] == "workflow"
    assert result["admitted"] is True
    assert len(store.saved) == 1


async def test_no_tier_returns_typed_unavailable(tmp_path):
    branch = _FakeBranch(proposal=[], verification=[], tmp_dir=tmp_path)
    branch.verification_certificate = {
        "certificate_hash": "abc",
        "task_id": "task_1",
        "branch_id": "branch_1",
    }
    mech = BranchSynthesisMechanism(shadow=_FakeShadow(branch))
    result = await mech.run(_request())
    assert result["materialization_tier"] == "unavailable"
    assert result["admitted"] is False
    assert "reason" in result
