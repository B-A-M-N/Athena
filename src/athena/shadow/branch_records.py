"""Durable record projection for shadow branches.

Split out of :mod:`athena.shadow.persistence` at a real ownership boundary:
persistence owns the preconditions for *committing* a shadow branch; this
module owns the shape of the record a branch is written as.

Two choices here are about restart safety rather than convenience:

* ``verification_certificate`` is coerced with ``dict(...)`` because legacy
  branches were constructed before certificates became immutable mappings, and
  a restart must still be able to load them;
* ``approval_continuation`` and ``environment_passport`` are each conditional
  on being present, so an absent approval or passport round-trips as ``None``
  rather than as an empty object that would read as "approved".
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from athena.protocol.tasks import WorkspaceSpec

if TYPE_CHECKING:
    from athena.shadow.engine import ShadowBranch

__all__ = ["branch_record", "workspace_record"]


def workspace_record(workspace: WorkspaceSpec) -> dict:
    return {
        "id": workspace.id,
        "root": workspace.root,
        "readable": [{"path": rule.path, "allow": rule.allow} for rule in workspace.readable],
        "writable": [{"path": rule.path, "allow": rule.allow} for rule in workspace.writable],
        "temp_root": workspace.temp_root,
        "execution_backend": workspace.execution_backend,
        "network_policy": workspace.network_policy.value,
        "mutation_mode": workspace.mutation_mode.value,
        "revision": workspace.revision,
    }


def branch_record(branch: ShadowBranch) -> dict:
    return {
        "id": branch.id,
        "task_id": branch.task_id,
        "base_workspace": workspace_record(branch.base_workspace),
        "shadow_workspace": workspace_record(branch.shadow_workspace),
        "proposal": branch.proposal,
        "status": branch.status,
        "results": [
            {
                "call_id": result.call_id,
                "capability_id": result.capability_id,
                "status": result.status.value,
                "output": result.output,
                "error": result.error,
                "ref_uri": result.ref_uri,
                "metadata": dict(result.metadata or {}),
            }
            for result in branch.results
        ],
        "rejected_requests": [
            {
                "capability_id": request.capability_id,
                "arguments": dict(request.arguments),
                "task_id": request.task_id,
                "session_id": request.session_id,
                "call_id": request.call_id,
                "origin": getattr(request.origin, "value", request.origin),
                "metadata": dict(request.metadata or {}),
            }
            for request in branch.rejected_requests
        ],
        "verification": branch.verification,
        "verification_started_at": branch.verification_started_at,
        "unsupported_resources": branch.unsupported_resources,
        # ``dict`` also keeps restart compatibility with legacy branches that
        # were constructed before certificates became immutable mappings.
        "verification_certificate": dict(branch.verification_certificate),
        "mutations": branch.mutations,
        "base_manifest": branch.base_manifest,
        "base_preimages": branch.base_preimages,
        "source_generation": branch.source_generation,
        "approval_continuation": (
            dict(branch.approval_continuation) if branch.approval_continuation else None
        ),
        "environment_passport": (
            branch.environment_passport.to_record() if branch.environment_passport else None
        ),
        "environment_remediation": branch.environment_remediation,
        "error": branch.error,
        "commit_plan": branch.commit_plan,
        "commit_outcome": branch.commit_outcome,
        "commit_state": branch.commit_state,
        "commit_started_at": branch.commit_started_at,
        "commit_completed_at": branch.commit_completed_at,
        "checkpoint_id": branch.checkpoint_id,
        "policy_profile": branch.policy_profile,
        "created_at": branch.created_at,
    }
