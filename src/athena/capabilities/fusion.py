"""Model-visible bounded access to Athena's fusion machinery."""

from __future__ import annotations
from athena.capabilities.operations import native_descriptor

import dataclasses
import json
from typing import Any

from athena.protocol.capabilities import (
    CapabilityOrigin,
    CapabilityRequest,
    CapabilityResult,
    CapabilityResultStatus,
    EffectClass,
    ResourceClass,
)


class FusionCapability:
    """Expose experiments, forks, checkpoints, and branch control.

    Fusion remains one-agent orchestration: this capability delegates to the
    service-owned :class:`FusionOrchestrator`, which uses the normal dispatcher
    for shadow execution and verification. It never promotes a candidate into
    reality; the kernel's RealityCoordinator owns candidate→reality promotion.
    """

    descriptor = native_descriptor(
        id="fusion",
        description=(
            "Run bounded speculative experiments in a shadow workspace, inspect "
            "or discard candidates, create causal forks, and capture workspace "
            "checkpoints. Verified candidates remain awaiting reality promotion."
        ),
        input_schema={
            "type": "object",
            "required": ["operation"],
            "properties": {
                "operation": {
                    "type": "string",
                    "enum": [
                        "run",
                        "compare",
                        "status",
                        "discard",
                        "fork",
                        "checkpoint",
                        "inspect_checkpoint",
                        "release_checkpoint",
                        "synthesize",
                    ],
                },
                "branch_id": {"type": "string", "minLength": 1, "maxLength": 128},
                "proposal": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 100,
                    "items": {
                        "type": "object",
                        "required": ["capability_id", "arguments"],
                        "properties": {
                            "capability_id": {"type": "string", "minLength": 1, "maxLength": 128},
                            "arguments": {"type": "object"},
                        },
                        "additionalProperties": False,
                    },
                },
                "proposals": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 8,
                    "items": {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 100,
                        "items": {
                            "type": "object",
                            "required": ["capability_id", "arguments"],
                            "properties": {
                                "capability_id": {
                                    "type": "string",
                                    "minLength": 1,
                                    "maxLength": 128,
                                },
                                "arguments": {"type": "object"},
                            },
                            "additionalProperties": False,
                        },
                    },
                },
                "experiments": {
                    "type": "array",
                    "minItems": 2,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "required": [
                            "proposal",
                            "differentiator",
                            "target_requirements",
                            "expected_diagnostic_value",
                        ],
                        "properties": {
                            "proposal": {
                                "type": "array",
                                "minItems": 1,
                                "maxItems": 100,
                                "items": {
                                    "type": "object",
                                    "required": ["capability_id", "arguments"],
                                    "properties": {
                                        "capability_id": {"type": "string", "minLength": 1},
                                        "arguments": {"type": "object"},
                                    },
                                    "additionalProperties": False,
                                },
                            },
                            "differentiator": {"type": "string", "minLength": 1, "maxLength": 2000},
                            "target_requirements": {
                                "type": "array",
                                "items": {"type": "string", "minLength": 1},
                                "uniqueItems": True,
                            },
                            "expected_diagnostic_value": {
                                "type": "string",
                                "minLength": 1,
                                "maxLength": 2000,
                            },
                            "estimated_verification_cost": {"type": "number", "minimum": 0},
                        },
                        "additionalProperties": False,
                    },
                },
                "invariants": {
                    "type": "array",
                    "maxItems": 100,
                    "items": {
                        "type": "object",
                        "required": ["description"],
                        "properties": {
                            "id": {"type": "string", "maxLength": 128},
                            "description": {"type": "string", "minLength": 1, "maxLength": 2000},
                            "required": {"type": "boolean"},
                            "verification": {
                                "type": "object",
                                "required": ["type"],
                                "properties": {
                                    "type": {
                                        "type": "string",
                                        "enum": [
                                            "command",
                                            "file",
                                            "artifact_predicate",
                                            "capability_check",
                                            "model_judgment",
                                            "manual",
                                        ],
                                    },
                                    "command": {"type": "string", "maxLength": 10000},
                                    "path": {"type": "string", "maxLength": 2048},
                                    "predicate": {"type": "string", "maxLength": 10000},
                                    "capability": {"type": "string", "maxLength": 128},
                                },
                                "additionalProperties": False,
                            },
                        },
                        "additionalProperties": False,
                    },
                },
                "profile": {"type": "string", "maxLength": 128},
                "auto_fork_on_failure": {"type": "boolean"},
                "after_event_sequence": {"type": "integer", "minimum": 0},
                "capture_checkpoint": {"type": "boolean"},
                "checkpoint_id": {"type": "string"},
                "label": {"type": "string"},
                "reason": {"type": "string"},
                "changes_from_previous": {"type": "string", "minLength": 1, "maxLength": 2000},
                "parallel": {"type": "boolean"},
                "max_parallel": {"type": "integer", "minimum": 1, "maximum": 4},
            },
            "oneOf": [
                {"properties": {"operation": {"const": "run"}}, "required": ["proposal"]},
                {
                    "properties": {"operation": {"const": "compare"}},
                    "anyOf": [{"required": ["proposals"]}, {"required": ["experiments"]}],
                },
                {
                    "properties": {"operation": {"enum": ["status", "discard"]}},
                    "required": ["branch_id"],
                },
                {
                    "properties": {"operation": {"const": "fork"}},
                    "required": ["after_event_sequence"],
                },
                {
                    "properties": {"operation": {"const": "inspect_checkpoint"}},
                    "required": ["checkpoint_id"],
                },
                {
                    "properties": {"operation": {"const": "release_checkpoint"}},
                    "required": ["checkpoint_id"],
                },
                {
                    "properties": {"operation": {"const": "synthesize"}},
                    "required": ["branch_id"],
                },
                {"properties": {"operation": {"const": "checkpoint"}}},
            ],
            "additionalProperties": False,
        },
        effects=frozenset(
            {
                EffectClass.READ_LOCAL,
                EffectClass.WRITE_LOCAL,
                EffectClass.DELETE,
                EffectClass.EXECUTE,
                EffectClass.SPAWN_PROCESS,
            }
        ),
        resources=frozenset({ResourceClass.STATE}),
        origin=CapabilityOrigin.NATIVE,
    )

    def __init__(self, service: Any) -> None:
        self._service = service

    async def invoke(self, request: CapabilityRequest, *, context=None, **kw):
        args = dict(request.arguments or {})
        operation = str(args.get("operation") or "")
        task_id = request.task_id
        if task_id is None:
            return _result(request, ok=False, error="fusion requires a task scope")
        try:
            orchestrator = self._service.fusion_orchestrator()
            if operation == "run":
                proposal = [dict(item) for item in args.get("proposal") or ()]
                if not proposal:
                    return _result(request, ok=False, error="run requires a non-empty proposal")
                outcome = await orchestrator.run_experiment(
                    task_id=task_id,
                    proposal=proposal,
                    invariants=[dict(item) for item in args.get("invariants") or ()],
                    profile=args.get("profile"),
                    auto_fork_on_failure=bool(args.get("auto_fork_on_failure", True)),
                )
                return _result(
                    request,
                    output=json.dumps(dataclasses.asdict(outcome)),
                    metadata={
                        "operation": operation,
                        "branch_id": outcome.branch_id,
                        "speculative_status": outcome.status,
                        "diagnostic": dict(outcome.failure_record.get("diagnostic") or {}),
                        "failure_record": dict(outcome.failure_record),
                        "changes_from_previous": str(args.get("changes_from_previous") or ""),
                    },
                )
            if operation == "compare":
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
                    return _result(
                        request,
                        output=json.dumps(outcome),
                        metadata={
                            "operation": operation,
                            "comparison_id": outcome.get("comparison_id"),
                        },
                    )
                proposals = [
                    [dict(step) for step in proposal] for proposal in args.get("proposals") or ()
                ]
                if len(proposals) < 2:
                    return _result(
                        request,
                        ok=False,
                        error="compare requires at least two proposals",
                    )
                outcome = await orchestrator.compare(
                    task_id=task_id,
                    proposals=proposals,
                    invariants=[dict(item) for item in args.get("invariants") or ()],
                    profile=args.get("profile"),
                    parallel=bool(args.get("parallel", False)),
                    max_parallel=int(args.get("max_parallel") or 2),
                )
                return _result(
                    request,
                    output=json.dumps(outcome),
                    metadata={
                        "operation": operation,
                        "comparison_id": outcome.get("comparison_id"),
                        "verified_count": outcome.get("verified_count", 0),
                        "comparative_evidence": {
                            str(item.get("branch_id")): dict(item.get("comparative_evidence") or {})
                            for item in outcome.get("candidates", ())
                            if item.get("branch_id")
                        },
                    },
                )

            if operation == "synthesize":
                branch = _owned_branch(orchestrator, str(args.get("branch_id") or ""), task_id)
                if branch is None:
                    return _result(request, ok=False, error="branch not found")
                outcome = await orchestrator.synthesize_from_branch(
                    _build_synthesis_request(branch, task_id)
                )
                return _result(
                    request,
                    output=json.dumps(outcome),
                    metadata={
                        "operation": operation,
                        "branch_id": branch.id,
                        "admitted": bool(outcome.get("admitted")),
                    },
                )

            branch_id = str(args.get("branch_id") or "")
            if operation == "status":
                branch = _owned_branch(orchestrator, branch_id, task_id)
                if branch is None:
                    return _result(request, ok=False, error="branch not found")
                return _result(request, output=json.dumps(_branch_record(branch)))
            if operation == "discard":
                branch = _owned_branch(orchestrator, branch_id, task_id)
                if branch is None:
                    return _result(request, ok=False, error="branch not found")
                outcome = await orchestrator.shadow.discard(
                    branch, reason=str(args.get("reason") or "discarded by operator")
                )
                return _result(request, output=json.dumps(outcome))
            if operation == "fork":
                if "after_event_sequence" not in args:
                    return _result(request, ok=False, error="fork requires after_event_sequence")
                outcome = await orchestrator.fork_from_event(
                    task_id=task_id,
                    after_event_sequence=int(args["after_event_sequence"]),
                    capture_checkpoint=bool(args.get("capture_checkpoint", False)),
                    checkpoint_id=args.get("checkpoint_id"),
                )
                return _result(request, output=json.dumps(outcome))
            if operation == "checkpoint":
                workspace = getattr(context, "workspace", None)
                if workspace is None:
                    return _result(request, ok=False, error="checkpoint requires workspace context")
                outcome = await orchestrator.capture_checkpoint(
                    task_id=task_id,
                    workspace_root=workspace.root,
                    label=str(args.get("label") or "operator checkpoint"),
                )
                return _result(request, output=json.dumps(outcome))
            if operation == "inspect_checkpoint":
                checkpoint_id = str(args.get("checkpoint_id") or "")
                if not checkpoint_id:
                    return _result(
                        request,
                        ok=False,
                        error="checkpoint_id is required",
                    )
                outcome = await orchestrator.checkpoints.inspect(checkpoint_id)
                if not _checkpoint_owned_by_task(outcome, task_id):
                    return _result(request, ok=False, error="checkpoint not found")
                return _result(request, output=json.dumps(outcome))
            if operation == "release_checkpoint":
                checkpoint_id = str(args.get("checkpoint_id") or "")
                if not checkpoint_id:
                    return _result(
                        request,
                        ok=False,
                        error="checkpoint_id is required",
                    )
                inspected = await orchestrator.checkpoints.inspect(checkpoint_id)
                if not _checkpoint_owned_by_task(inspected, task_id):
                    return _result(request, ok=False, error="checkpoint not found")
                released = await orchestrator.checkpoints.release(
                    checkpoint_id,
                    owner=task_id,
                )
                return _result(
                    request,
                    output=json.dumps(
                        {
                            "checkpoint_id": checkpoint_id,
                            "released": True,
                            "deleted": bool(released),
                        }
                    ),
                )
            return _result(request, ok=False, error=f"unknown fusion operation: {operation}")
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            return _result(request, ok=False, error=str(exc))


def _branch_record(branch: Any) -> dict[str, Any]:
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


def _owned_branch(orchestrator: Any, branch_id: str, task_id: str) -> Any | None:
    branch = orchestrator.shadow.get_branch(branch_id)
    if branch is None or branch.task_id != task_id:
        return None
    return branch


def _checkpoint_owned_by_task(checkpoint: Any, task_id: str) -> bool:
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


def _build_synthesis_request(branch: Any, task_id: str):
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


def _result(
    request,
    *,
    ok: bool = True,
    output: str = "",
    error: str | None = None,
    metadata: dict[str, Any] | None = None,
):
    return CapabilityResult(
        request.call_id,
        request.capability_id,
        CapabilityResultStatus.OK if ok else CapabilityResultStatus.FAILED,
        output=output,
        error=error,
        metadata=metadata or {},
    )


__all__ = ["FusionCapability"]
