"""Task-scoping and dispatch contracts for the fusion capability.

Extracted from `FusionCapability.invoke` into
`athena.capabilities.fusion_operations`.  The security-relevant contract is
that every handler is *task-scoped*: a caller must not be able to name
another task's branch or checkpoint and have the operation act on it.

That boundary is what `owned_branch` and `checkpoint_owned_by_task` exist to
enforce, so they are tested directly here rather than only through a composed
integration path.
"""

from __future__ import annotations

from types import SimpleNamespace


from athena.capabilities.fusion_operations import (
    branch_record,
    build_synthesis_request,
    checkpoint_owned_by_task,
    owned_branch,
    run_fusion_operation,
)


class _Shadow:
    def __init__(self, branches):
        self._branches = branches

    def get_branch(self, branch_id):
        return self._branches.get(branch_id)


class _Orchestrator:
    def __init__(self, branches=None):
        self.shadow = _Shadow(branches or {})


class TestOwnedBranch:
    def test_branch_of_another_task_is_not_visible(self):
        orch = _Orchestrator({"b1": SimpleNamespace(id="b1", task_id="task-other")})
        assert owned_branch(orch, "b1", "task-1") is None

    def test_branch_of_this_task_is_visible(self):
        branch = SimpleNamespace(id="b1", task_id="task-1")
        assert owned_branch(_Orchestrator({"b1": branch}), "b1", "task-1") is branch

    def test_unknown_branch_is_none(self):
        assert owned_branch(_Orchestrator(), "missing", "task-1") is None

    def test_empty_branch_id_is_none(self):
        assert owned_branch(_Orchestrator(), "", "task-1") is None


class TestCheckpointOwnedByTask:
    def test_matching_owner_is_accepted(self):
        assert checkpoint_owned_by_task({"task_id": "task-1"}, "task-1") is True

    def test_other_owner_is_rejected(self):
        assert checkpoint_owned_by_task({"task_id": "task-2"}, "task-1") is False

    def test_ownerless_checkpoint_fails_closed(self):
        """An ownerless checkpoint is never inferred to belong to this task."""
        assert checkpoint_owned_by_task({}, "task-1") is False
        assert checkpoint_owned_by_task({"task_id": None}, "task-1") is False

    def test_non_dict_checkpoint_fails_closed(self):
        assert checkpoint_owned_by_task(object(), "task-1") is False

    def test_owner_is_compared_as_text(self):
        assert checkpoint_owned_by_task({"task_id": 1}, "1") is True


class TestBranchRecord:
    def test_record_exposes_commit_and_verification_state(self):
        branch = SimpleNamespace(
            id="b1",
            task_id="task-1",
            status="VERIFIED",
            proposal=({"capability_id": "fs.read"},),
            verification=(),
            mutations=(),
            commit_plan=None,
            commit_outcome=None,
            commit_state="none",
            commit_started_at=None,
            commit_completed_at=None,
            checkpoint_id=None,
            error=None,
            policy_profile="default",
            created_at="2026-01-01",
        )
        record = branch_record(branch)
        assert record["id"] == "b1"
        assert record["commit_state"] == "none"
        assert record["verification"] == ()


class TestRunFusionOperation:
    def _request(self):
        return SimpleNamespace(call_id="call-1", capability_id="fusion")

    async def test_unknown_operation_fails_closed(self):
        result = await run_fusion_operation(
            _Orchestrator(), self._request(), {"operation": "nope"}, task_id="task-1", context=None
        )
        assert result.error == "unknown fusion operation: nope"

    async def test_run_requires_a_non_empty_proposal(self):
        result = await run_fusion_operation(
            _Orchestrator(), self._request(), {"operation": "run"}, task_id="task-1", context=None
        )
        assert result.error == "run requires a non-empty proposal"

    async def test_compare_requires_two_proposals(self):
        result = await run_fusion_operation(
            _Orchestrator(),
            self._request(),
            {"operation": "compare", "proposals": [[{"capability_id": "fs.read"}]]},
            task_id="task-1",
            context=None,
        )
        assert result.error == "compare requires at least two proposals"

    async def test_status_refuses_another_tasks_branch(self):
        orch = _Orchestrator({"b1": SimpleNamespace(id="b1", task_id="task-other")})
        result = await run_fusion_operation(
            orch,
            self._request(),
            {"operation": "status", "branch_id": "b1"},
            task_id="task-1",
            context=None,
        )
        assert result.error == "branch not found"

    async def test_fork_requires_an_event_sequence(self):
        result = await run_fusion_operation(
            _Orchestrator(), self._request(), {"operation": "fork"}, task_id="task-1", context=None
        )
        assert result.error == "fork requires after_event_sequence"

    async def test_checkpoint_requires_workspace_context(self):
        result = await run_fusion_operation(
            _Orchestrator(),
            self._request(),
            {"operation": "checkpoint"},
            task_id="task-1",
            context=SimpleNamespace(workspace=None),
        )
        assert result.error == "checkpoint requires workspace context"

    async def test_inspect_checkpoint_requires_an_id(self):
        result = await run_fusion_operation(
            _Orchestrator(),
            self._request(),
            {"operation": "inspect_checkpoint"},
            task_id="task-1",
            context=None,
        )
        assert result.error == "checkpoint_id is required"


class _Certificate:
    def to_record(self):
        return {"certificate_hash": "abc", "environment_fingerprint": "env-1"}


class TestBuildSynthesisRequest:
    def test_trace_carries_branch_identity_and_digest(self):
        branch = SimpleNamespace(
            id="b1",
            proposal=({"capability_id": "fs.read"},),
            mutations=({"path": "src/a.py"},),
            verification=({"ok": True},),
            base_manifest="manifest-1",
            verification_certificate=_Certificate(),
            trace_bundle_digest=None,
        )
        request = build_synthesis_request(branch, "task-1")
        assert request.branch_id == "b1"
        assert request.task_id == "task-1"
        assert request.trace.branch_id == "b1"
        # The digest is stamped onto the branch so the caller can verify it.
        assert branch.trace_bundle_digest == request.trace.digest()
        assert request.affected_resources == ("src/a.py",)
