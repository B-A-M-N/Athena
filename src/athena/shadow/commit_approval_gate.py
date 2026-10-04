"""Operator-approval gate for a candidate branch commit.

Split out of ``ShadowEngine.commit`` at a real ownership boundary: the
engine decides WHEN a verified candidate commits; this module decides whether
a commit plan may proceed without (or with) an operator approval.

The gate exists because **a deletion is not implied by a verified diff.**
Verification proves the candidate is correct; it does not grant permission to
delete a real file.  So a plan containing deletions halts for approval, and
the approval is bound to a digest of the plan's semantics — if the plan
changes while approval is pending, the approval is refused rather than
replayed against different work.
"""

from __future__ import annotations

from typing import Any

from athena.shadow.persistence import commit_plan_digest

__all__ = ["STALE_COMMIT_PLAN", "gate_commit_approval"]

#: Commit state recorded when a pending approval no longer matches the plan.
STALE_COMMIT_PLAN = "STALE_COMMIT_PLAN"


async def gate_commit_approval(
    engine: Any,
    branch: Any,
    changes: dict,
    commit_plan: list[dict],
    *,
    approval_id: str | None,
) -> dict | None:
    """Return a terminal result when the commit must halt, else ``None``.

    ``None`` means the plan may proceed to the apply phase.  A returned dict
    is already the caller-facing outcome, with the branch state persisted.
    """
    plan_digest = commit_plan_digest(commit_plan)
    previous_plan_digest = str((branch.commit_outcome or {}).get("plan_digest") or "")
    if branch.commit_state == "AWAITING_APPROVAL" and previous_plan_digest != plan_digest:
        # The durable plan moved under a pending approval.  Replaying that
        # approval against different work would apply something the operator
        # never saw, so the branch is quarantined instead.
        branch.status = "RECOVERY_REQUIRED"
        branch.commit_state = STALE_COMMIT_PLAN
        branch.error = "durable candidate commit plan changed; approval cannot be replayed"
        engine._persist_branches()
        return {"status": "RECOVERY_REQUIRED", "branch": branch.id, "error": branch.error}

    if changes["deleted"] and approval_id is None:
        return await _request_approval(engine, branch, changes, plan_digest, commit_plan)

    if changes["deleted"]:
        expected_approval_id = str((branch.commit_outcome or {}).get("approval_id") or "")
        if not expected_approval_id or approval_id != expected_approval_id:
            branch.error = "candidate apply approval does not match the durable commit plan"
            engine._persist_branches()
            return {
                "status": "APPROVAL_REQUIRED",
                "branch": branch.id,
                "deleted": list(changes["deleted"]),
                "error": branch.error,
            }
    return None


async def _request_approval(
    engine: Any,
    branch: Any,
    changes: dict,
    plan_digest: str,
    commit_plan: list[dict],
) -> dict:
    """Persist the pending approval request and halt the commit."""
    branch.commit_plan = commit_plan
    branch.commit_state = "AWAITING_APPROVAL"
    branch.commit_outcome = {
        "status": "approval_required",
        "deleted": list(changes["deleted"]),
        "plan_digest": plan_digest,
    }
    branch.error = "candidate deletion requires operator approval"
    engine._persist_branches()
    try:
        candidate_approval_id = await engine._request_candidate_apply_approval(branch, plan_digest)
    except Exception as exc:  # preserve the candidate if approval persistence fails
        branch.error = f"candidate approval request failed: {exc}"
        engine._persist_branches()
        return {
            "status": "APPROVAL_REQUIRED",
            "branch": branch.id,
            "deleted": list(changes["deleted"]),
            "error": branch.error,
        }
    if not candidate_approval_id:
        branch.error = "candidate approval authority is unavailable"
        engine._persist_branches()
        return {
            "status": "APPROVAL_REQUIRED",
            "branch": branch.id,
            "deleted": list(changes["deleted"]),
            "error": branch.error,
        }
    branch.commit_outcome["approval_id"] = candidate_approval_id
    engine._persist_branches()
    return {
        "status": "APPROVAL_REQUIRED",
        "branch": branch.id,
        "deleted": list(changes["deleted"]),
        "approval_id": candidate_approval_id,
        "plan_digest": plan_digest,
        "error": branch.error,
    }
