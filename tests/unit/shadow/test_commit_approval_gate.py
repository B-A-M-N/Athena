"""Operator-approval gate for candidate branch commits.

Extracted from `ShadowEngine.commit` into
`athena.shadow.commit_approval_gate`.  The invariant pinned here: **a
deletion is not implied by a verified diff.**  Verification proves a
candidate is correct; it does not grant permission to delete a real file, so
a plan containing deletions halts for approval, and the approval is bound to
a digest of the plan's semantics.
"""

from __future__ import annotations

from types import SimpleNamespace

from athena.shadow.commit_approval_gate import STALE_COMMIT_PLAN, gate_commit_approval


class _Engine:
    def __init__(self, approval_id="approval-1", fail=False):
        self._approval_id = approval_id
        self._fail = fail
        self.persisted = 0
        self.requested: list[str] = []

    def _persist_branches(self):
        self.persisted += 1

    async def _request_candidate_apply_approval(self, branch, plan_digest):
        if self._fail:
            raise RuntimeError("approval store unavailable")
        self.requested.append(plan_digest)
        return self._approval_id


def _branch(**overrides):
    base = {
        "id": "branch-1",
        "status": "VERIFIED",
        "commit_state": "NOT_STARTED",
        "commit_outcome": {},
        "error": None,
    }
    base.update(overrides)
    return SimpleNamespace(**base)


class TestNoDeletionIsFree:
    async def test_plan_without_deletions_proceeds(self):
        engine = _Engine()
        branch = _branch()
        halted = await gate_commit_approval(
            engine, branch, {"deleted": []}, [{"call_id": "c1"}], approval_id=None
        )
        assert halted is None
        assert engine.requested == []

    async def test_deletion_without_approval_halts_and_requests(self):
        engine = _Engine()
        branch = _branch()
        halted = await gate_commit_approval(
            engine, branch, {"deleted": ["a.txt"]}, [{"call_id": "c1"}], approval_id=None
        )
        assert halted["status"] == "APPROVAL_REQUIRED"
        assert halted["approval_id"] == "approval-1"
        assert branch.commit_state == "AWAITING_APPROVAL"
        assert engine.requested, "an approval request must be made durable"


class TestApprovalBinding:
    async def test_mismatched_approval_is_refused(self):
        """An approval from a different plan must not apply this one."""
        engine = _Engine()
        branch = _branch(
            commit_state="COMMITTING",
            commit_outcome={"approval_id": "approval-other"},
        )
        halted = await gate_commit_approval(
            engine, branch, {"deleted": ["a.txt"]}, [{"call_id": "c1"}], approval_id="approval-x"
        )
        assert halted["status"] == "APPROVAL_REQUIRED"
        assert "does not match" in halted["error"]

    async def test_missing_approval_id_is_refused(self):
        engine = _Engine()
        branch = _branch(commit_state="COMMITTING", commit_outcome={})
        halted = await gate_commit_approval(
            engine, branch, {"deleted": ["a.txt"]}, [{"call_id": "c1"}], approval_id="approval-1"
        )
        assert halted["status"] == "APPROVAL_REQUIRED"

    async def test_matching_approval_on_an_unchanged_plan_proceeds(self):
        """The approval the operator gave is for exactly this plan, so it applies."""
        from athena.shadow.persistence import commit_plan_digest

        engine = _Engine()
        plan = [{"call_id": "c1", "capability_id": "fs.write"}]
        branch = _branch(
            commit_state="COMMITTING",
            commit_outcome={
                "approval_id": "approval-1",
                "plan_digest": commit_plan_digest(plan),
            },
        )
        halted = await gate_commit_approval(
            engine, branch, {"deleted": ["a.txt"]}, plan, approval_id="approval-1"
        )
        assert halted is None


class TestPlanChangeQuarantine:
    async def test_plan_change_under_pending_approval_is_quarantined(self):
        """Replaying an approval against changed work would apply unseen work."""
        engine = _Engine()
        branch = _branch(
            commit_state="AWAITING_APPROVAL",
            commit_outcome={"plan_digest": "digest-of-the-old-plan"},
        )
        halted = await gate_commit_approval(
            engine, branch, {"deleted": []}, [{"call_id": "c1-new"}], approval_id=None
        )
        assert halted["status"] == "RECOVERY_REQUIRED"
        assert branch.commit_state == STALE_COMMIT_PLAN
        assert "cannot be replayed" in halted["error"]
        assert engine.requested == [], "no new approval may be requested after a plan change"


class TestApprovalPersistenceFailure:
    async def test_failing_approval_request_preserves_the_candidate(self):
        engine = _Engine(fail=True)
        branch = _branch()
        halted = await gate_commit_approval(
            engine, branch, {"deleted": ["a.txt"]}, [{"call_id": "c1"}], approval_id=None
        )
        assert halted["status"] == "APPROVAL_REQUIRED"
        assert "approval request failed" in halted["error"]

    async def test_unavailable_approval_authority_fails_closed(self):
        engine = _Engine(approval_id=None)
        branch = _branch()
        halted = await gate_commit_approval(
            engine, branch, {"deleted": ["a.txt"]}, [{"call_id": "c1"}], approval_id=None
        )
        assert halted["status"] == "APPROVAL_REQUIRED"
        assert "unavailable" in halted["error"]
        assert "approval_id" not in halted
