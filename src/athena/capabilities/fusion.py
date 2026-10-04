"""Model-visible bounded access to Athena's fusion machinery."""

from __future__ import annotations
from athena.capabilities.operations import native_descriptor

from typing import Any

from athena.capabilities.fusion_operations import run_fusion_operation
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

    def __init__(self, fusion: Any) -> None:
        self._fusion = fusion

    async def invoke(self, request: CapabilityRequest, *, context=None, **kw):
        """Dispatch one fusion operation to its handler.

        Every handler is task-scoped and delegates to the service-owned
        orchestrator; this capability never promotes a candidate into
        reality.
        """
        args = dict(request.arguments or {})
        task_id = request.task_id
        if task_id is None:
            return _result(request, ok=False, error="fusion requires a task scope")
        try:
            return await run_fusion_operation(
                self._fusion,
                request,
                args,
                task_id=task_id,
                context=context,
            )
        except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
            return _result(request, ok=False, error=str(exc))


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
