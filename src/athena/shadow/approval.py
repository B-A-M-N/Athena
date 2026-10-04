"""Suspend/resume mechanics subordinate to the canonical shadow branch authority."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from athena.protocol.capabilities import (
    CapabilityRequest,
    CapabilityRequestOrigin,
    DispatchDirectives,
)
from athena.protocol.continuations import SuspendedCall
from athena.capabilities.dispatch_mechanisms import PolicyRevisionUnavailable
from athena.protocol.ids import new_id
from athena.shadow.persistence import manifest_fingerprint

if TYPE_CHECKING:
    from athena.shadow.engine import ShadowBranch, ShadowEngine

__all__ = ["BranchApprovalMechanism"]


def _policy_revision(dispatcher) -> str:
    policy = getattr(dispatcher, "policy", None)
    revision = getattr(policy, "revision", None)
    if not isinstance(revision, str) or not revision:
        raise PolicyRevisionUnavailable(
            "shadow dispatcher policy does not expose a replay-safe revision"
        )
    return revision


class BranchApprovalMechanism:
    """Persist, revalidate, and resume exact shadow approval continuations."""

    def __init__(self, engine: "ShadowEngine") -> None:
        self._engine = engine

    @staticmethod
    def request_record(result: SuspendedCall) -> dict[str, Any]:
        request = result.request
        return {
            "call_id": result.call_id,
            "capability_id": request.capability_id,
            "arguments": dict(request.arguments),
            "task_id": request.task_id,
            "session_id": request.session_id,
            "origin": getattr(request.origin, "value", request.origin),
            "metadata": dict(request.metadata),
        }

    async def continuation(
        self,
        branch: "ShadowBranch",
        result: SuspendedCall,
        operation_index: int,
    ) -> dict[str, Any]:
        engine = self._engine
        return {
            "approval_id": result.approval_id,
            "operation_index": operation_index,
            "request": self.request_record(result),
            "remaining_operations": [dict(item) for item in branch.proposal[operation_index + 1 :]],
            "base_fingerprint": manifest_fingerprint(branch.base_manifest),
            "candidate_fingerprint": manifest_fingerprint(
                await engine._manifest_async(branch.shadow_workspace.root)
            ),
            "policy_profile": branch.policy_profile,
            "policy_revision": _policy_revision(engine._dispatcher),
            "environment_fingerprint": (
                branch.environment_passport.fingerprint if branch.environment_passport else ""
            ),
        }

    async def resolve(
        self,
        branch: "ShadowBranch",
        approval_id: str,
        *,
        granted: bool,
    ) -> dict[str, Any]:
        from athena.shadow.engine import BranchStatus

        pending = branch.approval_continuation
        if branch.status != BranchStatus.WAITING_APPROVAL or not pending:
            raise RuntimeError(f"branch {branch.id} is not waiting for approval")
        if str(pending.get("approval_id") or "") != approval_id:
            raise ValueError("approval identity does not match the branch continuation")
        if not granted:
            branch.approval_continuation = None
            branch.error = (
                f"approval denied for shadow branch operation {pending['operation_index']}"
            )
            branch.status = BranchStatus.FAILED
            self._engine._persist_branches()
            return {"status": branch.status, "reason": "approval_denied"}
        if not await self._is_current(branch, pending):
            branch.approval_continuation = None
            branch.error = "shadow approval continuation is stale; candidate recovery required"
            branch.status = BranchStatus.RECOVERY_REQUIRED
            self._engine._persist_branches()
            return {"status": branch.status, "reason": "stale_continuation"}
        raw = dict(pending.get("request") or {})
        request = CapabilityRequest(
            capability_id=str(raw["capability_id"]),
            arguments=dict(raw.get("arguments") or {}),
            task_id=raw.get("task_id"),
            session_id=raw.get("session_id"),
            call_id=str(raw.get("call_id") or new_id("call")),
            origin=CapabilityRequestOrigin.TRUSTED_ORCHESTRATION,
            metadata=dict(raw.get("metadata") or {}),
        )
        result = await self._engine._dispatcher.dispatch(
            request,
            workspace=branch.shadow_workspace,
            profile=branch.policy_profile,
            directives=DispatchDirectives(approval_id=approval_id),
            verification_environment=getattr(self._engine, "_verification_environment", None),
        )
        if isinstance(result, SuspendedCall):
            branch.approval_continuation = {
                **pending,
                "approval_id": result.approval_id,
                "request": self.request_record(result),
                "candidate_fingerprint": manifest_fingerprint(
                    await self._engine._manifest_async(branch.shadow_workspace.root)
                ),
            }
            self._engine._persist_branches()
            return {"status": branch.status, "reason": "approval_expired"}
        if result.status.value != "ok":
            branch.results.append(result)
            branch.approval_continuation = None
            branch.error = f"approved shadow operation failed: {result.error}"
            branch.status = BranchStatus.FAILED
            self._engine._persist_branches()
            return {"status": branch.status, "reason": "approved_operation_failed"}
        branch.results.append(result)
        branch.approval_continuation = None
        branch.error = None
        branch.status = BranchStatus.EXECUTING
        self._engine._persist_branches()
        return await self._execute_remaining(branch, int(pending["operation_index"]) + 1)

    async def _is_current(self, branch: "ShadowBranch", pending: dict[str, Any]) -> bool:
        current_base = manifest_fingerprint(
            await self._engine._manifest_async(branch.base_workspace.root)
        )
        current_candidate = manifest_fingerprint(
            await self._engine._manifest_async(branch.shadow_workspace.root)
        )
        return bool(
            current_base == pending.get("base_fingerprint")
            and current_candidate == pending.get("candidate_fingerprint")
            and branch.environment_passport is not None
            and branch.environment_passport.available
            and branch.environment_passport.fingerprint == pending.get("environment_fingerprint")
            and branch.policy_profile == pending.get("policy_profile")
            and _policy_revision(self._engine._dispatcher) == str(pending.get("policy_revision"))
        )

    async def _execute_remaining(self, branch: "ShadowBranch", start: int) -> dict[str, Any]:
        from athena.shadow.engine import BranchStatus

        for index in range(start, len(branch.proposal)):
            op = dict(branch.proposal[index])
            request = CapabilityRequest(
                capability_id=str(op["capability_id"]),
                arguments=dict(op.get("arguments") or {}),
                task_id=branch.task_id,
                call_id=new_id("call"),
                origin=CapabilityRequestOrigin.TRUSTED_ORCHESTRATION,
                metadata={
                    "shadow_branch_id": branch.id,
                    "shadow_operation_index": index,
                },
            )
            result = await self._engine._dispatcher.dispatch(
                request,
                workspace=branch.shadow_workspace,
                profile=branch.policy_profile,
            )
            if isinstance(result, SuspendedCall):
                branch.rejected_requests.append(result.request)
                branch.approval_continuation = await self.continuation(branch, result, index)
                branch.error = f"WAITING_APPROVAL: op {index} ({op['capability_id']})"
                branch.status = BranchStatus.WAITING_APPROVAL
                self._engine._persist_branches()
                return {"status": branch.status, "reason": "approval_required"}
            if result.status.value != "ok":
                branch.results.append(result)
                branch.error = f"op {index} ({op['capability_id']}) failed: {result.error}"
                branch.status = BranchStatus.FAILED
                self._engine._persist_branches()
                return {"status": branch.status, "reason": "operation_failed"}
            branch.results.append(result)
            self._engine._persist_branches()
        return {"status": branch.status, "reason": "operations_completed"}
