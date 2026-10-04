"""Operation handlers behind the model-visible ``fusion`` capability.

Split out of :class:`~athena.capabilities.fusion.FusionCapability` at a real
ownership boundary: the capability owns the descriptor and the dispatch
entry point; this module owns what each operation actually does.

Every handler is task-scoped.  Branch and checkpoint lookups go through
``_owned_branch`` / ``_checkpoint_owned_by_task``, so a caller can never name
another task's branch or checkpoint and have the operation act on it.

Fusion remains one-agent orchestration: these handlers delegate to the
service-owned orchestrator and never promote a candidate into reality.
"""

from __future__ import annotations

import dataclasses
import json
from typing import Any

__all__ = [
    "branch_record",
    "checkpoint_owned_by_task",
    "owned_branch",
    "run_fusion_operation",
]


async def run_fusion_operation(
    orchestrator: Any,
    request: Any,
    args: dict[str, Any],
    *,
    task_id: str,
    context: Any,
) -> Any:
    """Execute one fusion operation and return its capability result."""
    operation = str(args.get("operation") or "")
    if operation == "run":
        return await _run_experiment(orchestrator, request, args, task_id=task_id)
    if operation == "compare":
        return await _compare(orchestrator, request, args, task_id=task_id)
    if operation == "synthesize":
        return await _synthesize(orchestrator, request, args, task_id=task_id)
    branch_id = str(args.get("branch_id") or "")
    if operation == "status":
        return await _status(orchestrator, request, branch_id, task_id=task_id)
    if operation == "discard":
        return await _discard(orchestrator, request, args, branch_id, task_id=task_id)
    if operation == "fork":
        return await _fork(orchestrator, request, args, task_id=task_id)
    if operation == "checkpoint":
        return await _capture_checkpoint(
            orchestrator, request, args, task_id=task_id, context=context
        )
    if operation == "inspect_checkpoint":
        return await _inspect_checkpoint(orchestrator, request, args, task_id=task_id)
    if operation == "release_checkpoint":
        return await _release_checkpoint(orchestrator, request, args, task_id=task_id)
    return fusion_result(request, ok=False, error=f"unknown fusion operation: {operation}")


async def _run_experiment(orchestrator, request, args, *, task_id):
    proposal = [dict(item) for item in args.get("proposal") or ()]
    if not proposal:
        return fusion_result(request, ok=False, error="run requires a non-empty proposal")
    outcome = await orchestrator.run_experiment(
        task_id=task_id,
        proposal=proposal,
        invariants=[dict(item) for item in args.get("invariants") or ()],
        profile=args.get("profile"),
        auto_fork_on_failure=bool(args.get("auto_fork_on_failure", True)),
    )
    return fusion_result(
        request,
        output=json.dumps(dataclasses.asdict(outcome)),
        metadata={
            "operation": "run",
            "branch_id": outcome.branch_id,
            "speculative_status": outcome.status,
            "diagnostic": dict(outcome.failure_record.get("diagnostic") or {}),
            "failure_record": dict(outcome.failure_record),
            "changes_from_previous": str(args.get("changes_from_previous") or ""),
        },
    )


async def _compare(orchestrator, request, args, *, task_id):
    """Compare either prepared experiments or competing proposals."""
    if args.get("experiments") is not None:
        experiments = [dict(item) for item in args.get("experiments") or ()]
        outcome = await orchestrator.compare_experiments(
            task_id=task_id,
            experiments=experiments,
            invariants=[dict(item) for item in args.get("invariants") or ()],
            profile=args.get("profile"),
            parallel=bool(args.get("parallel", False)),
            max_parallel=int(args.get("max_parallel") or 2),
        )
        return fusion_result(
            request,
            output=json.dumps(outcome),
            metadata={
                "operation": "compare",
                "comparison_id": outcome.get("comparison_id"),
            },
        )
    proposals = [[dict(step) for step in proposal] for proposal in args.get("proposals") or ()]
    if len(proposals) < 2:
        return fusion_result(request, ok=False, error="compare requires at least two proposals")
    outcome = await orchestrator.compare(
        task_id=task_id,
        proposals=proposals,
        invariants=[dict(item) for item in args.get("invariants") or ()],
        profile=args.get("profile"),
        parallel=bool(args.get("parallel", False)),
        max_parallel=int(args.get("max_parallel") or 2),
    )
    return fusion_result(
        request,
        output=json.dumps(outcome),
        metadata={
            "operation": "compare",
            "comparison_id": outcome.get("comparison_id"),
            "verified_count": outcome.get("verified_count", 0),
            "comparative_evidence": {
                str(item.get("branch_id")): dict(item.get("comparative_evidence") or {})
                for item in outcome.get("candidates", ())
                if item.get("branch_id")
            },
        },
    )


async def _synthesize(orchestrator, request, args, *, task_id):
    branch = owned_branch(orchestrator, str(args.get("branch_id") or ""), task_id)
    if branch is None:
        return fusion_result(request, ok=False, error="branch not found")
    outcome = await orchestrator.synthesize_from_branch(build_synthesis_request(branch, task_id))
    return fusion_result(
        request,
        output=json.dumps(outcome),
        metadata={
            "operation": "synthesize",
            "branch_id": branch.id,
            "admitted": bool(outcome.get("admitted")),
        },
    )


async def _status(orchestrator, request, branch_id, *, task_id):
    branch = owned_branch(orchestrator, branch_id, task_id)
    if branch is None:
        return fusion_result(request, ok=False, error="branch not found")
    return fusion_result(request, output=json.dumps(branch_record(branch)))


async def _discard(orchestrator, request, args, branch_id, *, task_id):
    branch = owned_branch(orchestrator, branch_id, task_id)
    if branch is None:
        return fusion_result(request, ok=False, error="branch not found")
    outcome = await orchestrator.shadow.discard(
        branch, reason=str(args.get("reason") or "discarded by operator")
    )
    return fusion_result(request, output=json.dumps(outcome))


async def _fork(orchestrator, request, args, *, task_id):
    if "after_event_sequence" not in args:
        return fusion_result(request, ok=False, error="fork requires after_event_sequence")
    outcome = await orchestrator.fork_from_event(
        task_id=task_id,
        after_event_sequence=int(args["after_event_sequence"]),
        capture_checkpoint=bool(args.get("capture_checkpoint", False)),
        checkpoint_id=args.get("checkpoint_id"),
    )
    return fusion_result(request, output=json.dumps(outcome))


async def _capture_checkpoint(orchestrator, request, args, *, task_id, context):
    workspace = getattr(context, "workspace", None)
    if workspace is None:
        return fusion_result(request, ok=False, error="checkpoint requires workspace context")
    outcome = await orchestrator.capture_checkpoint(
        task_id=task_id,
        workspace_root=workspace.root,
        label=str(args.get("label") or "operator checkpoint"),
    )
    return fusion_result(request, output=json.dumps(outcome))


async def _inspect_checkpoint(orchestrator, request, args, *, task_id):
    checkpoint_id = str(args.get("checkpoint_id") or "")
    if not checkpoint_id:
        return fusion_result(request, ok=False, error="checkpoint_id is required")
    outcome = await orchestrator.checkpoints.inspect(checkpoint_id)
    if not checkpoint_owned_by_task(outcome, task_id):
        return fusion_result(request, ok=False, error="checkpoint not found")
    return fusion_result(request, output=json.dumps(outcome))


async def _release_checkpoint(orchestrator, request, args, *, task_id):
    checkpoint_id = str(args.get("checkpoint_id") or "")
    if not checkpoint_id:
        return fusion_result(request, ok=False, error="checkpoint_id is required")
    inspected = await orchestrator.checkpoints.inspect(checkpoint_id)
    if not checkpoint_owned_by_task(inspected, task_id):
        return fusion_result(request, ok=False, error="checkpoint not found")
    released = await orchestrator.checkpoints.release(checkpoint_id, owner=task_id)
    return fusion_result(
        request,
        output=json.dumps(
            {"checkpoint_id": checkpoint_id, "released": True, "deleted": bool(released)}
        ),
    )


def fusion_result(request, *, ok: bool = True, output: str = "", error=None, metadata=None):
    """Build one capability result envelope for a fusion operation."""
    from athena.protocol.capabilities import CapabilityResult, CapabilityResultStatus

    return CapabilityResult(
        request.call_id,
        request.capability_id,
        CapabilityResultStatus.OK if ok else CapabilityResultStatus.FAILED,
        output=output,
        error=error,
        metadata=metadata or {},
    )


def branch_record(branch: Any) -> dict[str, Any]:
    return {
        "id": branch.id,
        "task_id": branch.task_id,
        "status": branch.status,
        "proposal": branch.proposal,
        "verification": branch.verification,
        "mutations": branch.mutations,
        "commit_plan": branch.commit_plan,
        "commit_outcome": branch.commit_outcome,
        "commit_state": branch.commit_state,
        "commit_started_at": branch.commit_started_at,
        "commit_completed_at": branch.commit_completed_at,
        "checkpoint_id": branch.checkpoint_id,
        "error": branch.error,
        "policy_profile": branch.policy_profile,
        "created_at": branch.created_at,
    }


def owned_branch(orchestrator: Any, branch_id: str, task_id: str) -> Any | None:
    branch = orchestrator.shadow.get_branch(branch_id)
    if branch is None or branch.task_id != task_id:
        return None
    return branch


def checkpoint_owned_by_task(checkpoint: Any, task_id: str) -> bool:
    """Keep checkpoint inspection/release inside the creating task scope.

    Production inspection/release fail closed when ownership is absent
    (audit item 13): a checkpoint without ``task_id`` is never inferred as
    owned by the current task, and no environment switch widens that
    boundary.
    """
    if not isinstance(checkpoint, dict):
        return False
    owner = checkpoint.get("task_id")
    if owner is None:
        # Ownerless checkpoints are never operator-reachable through an
        # environment switch; legacy/test adapters inject ownership explicitly.
        return False
    return str(owner) == task_id


def build_synthesis_request(branch: Any, task_id: str):
    """Build the canonical branch evidence bundle for synthesis."""
    from athena.protocol.fusion import SynthesisFromBranchRequest, TraceBundle

    certificate = (
        branch.verification_certificate.to_record()
        if hasattr(branch, "verification_certificate")
        else {}
    )
    mutations = tuple(dict(m) for m in getattr(branch, "mutations", ()) or ())
    verification = tuple(dict(v) for v in getattr(branch, "verification", ()) or ())
    affected = tuple(
        sorted(
            {
                str(m.get("path") or m.get("resource") or "")
                for m in mutations
                if m.get("path") or m.get("resource")
            }
        )
    )
    workspace_fp = str(
        getattr(branch, "base_manifest", None) or certificate.get("candidate_fingerprint") or ""
    )
    proposal = tuple(
        dict(s)
        for s in (getattr(branch, "proposal", None) or ())
        if isinstance(s, dict) and s.get("capability_id")
    )
    trace = TraceBundle(
        branch_id=str(branch.id),
        task_id=str(task_id),
        capability_calls=proposal,
        mutations=mutations,
        affected_resources=affected,
        verification_receipts=verification,
        verification_certificate_digest=str(certificate.get("certificate_hash") or ""),
        workspace_fingerprint=workspace_fp,
        environment_fingerprint=str(certificate.get("environment_fingerprint") or ""),
    )
    if hasattr(branch, "trace_bundle_digest"):
        branch.trace_bundle_digest = trace.digest()
    return SynthesisFromBranchRequest(
        branch_id=branch.id,
        task_id=task_id,
        mutations=mutations,
        verification=verification,
        verification_certificate=certificate,
        affected_resources=affected,
        workspace_fingerprint=workspace_fp or None,
        environment_fingerprint=str(certificate.get("environment_fingerprint")) or None,
        trace=trace,
    )
