"""Capability-boundary tests for fusion branch ownership."""

from __future__ import annotations

from types import SimpleNamespace

from athena.capabilities.fusion import FusionCapability
from athena.protocol.capabilities import (
    CapabilityRequest,
    CapabilityResult,
    CapabilityResultStatus,
)
from athena.shadow.engine import ShadowEngine


class _Shadow:
    def __init__(self):
        self.branch = SimpleNamespace(
            id="branch-a",
            task_id="task-a",
            status="VERIFIED",
            proposal=[],
            verification=[],
            mutations=[],
            commit_plan=[],
            commit_outcome={},
            commit_state="NOT_STARTED",
            commit_started_at=None,
            commit_completed_at=None,
            checkpoint_id=None,
            error=None,
            policy_profile=None,
            created_at="2026-01-01T00:00:00+00:00",
        )

    def get_branch(self, branch_id):
        return self.branch if branch_id == self.branch.id else None


class _Orchestrator:
    def __init__(self):
        self.shadow = _Shadow()
        self.checkpoints = SimpleNamespace(
            inspect=self._inspect_checkpoint,
            release=self._release_checkpoint,
        )

    async def _inspect_checkpoint(self, checkpoint_id):
        return {
            "id": checkpoint_id,
            "task_id": "task-a",
            "metadata": {"type": "semantic_state_checkpoint"},
        }

    async def _release_checkpoint(self, checkpoint_id, *, owner):
        return owner == "task-a" and checkpoint_id == "ckpt-a"

    async def compare(self, **kwargs):
        return {
            "status": "COMPLETED",
            "candidate_count": len(kwargs["proposals"]),
            "reality_mutated": False,
        }


class _Service:
    def __init__(self):
        self.orchestrator = _Orchestrator()

    def fusion_orchestrator(self):
        return self.orchestrator

    async def undo_mutation(self, mutation_id):
        self.undone.append(mutation_id)
        return {"status": "ok", "rollback_id": f"undo-{mutation_id}"}


def _request(task_id, operation, **arguments):
    return CapabilityRequest(
        capability_id="fusion",
        task_id=task_id,
        call_id=f"fusion-{operation}",
        arguments={"operation": operation, **arguments},
    )


async def test_failed_shadow_commit_compensates_completed_mutations(tmp_path):
    service = _Service()
    service.undone = []
    engine = ShadowEngine(state_root=str(tmp_path))
    engine.bind_approval_ports(service)
    successful = CapabilityResult(
        "call-a",
        "fs",
        CapabilityResultStatus.OK,
        metadata={"mutation": {"mutation_id": "mutation-a"}},
    )
    failed = CapabilityResult(
        "call-b",
        "fs",
        CapabilityResultStatus.FAILED,
        error="conflict",
    )

    outcome = await engine._rollback_partial_commit([successful, failed])

    assert outcome == {"rolled_back": ["mutation-a"], "errors": []}
    assert service.undone == ["mutation-a"]


async def test_fusion_branch_controls_are_task_owned():
    capability = FusionCapability(_Service().fusion_orchestrator())

    own = await capability.invoke(_request("task-a", "status", branch_id="branch-a"))
    foreign = await capability.invoke(_request("task-b", "status", branch_id="branch-a"))

    assert own.status is CapabilityResultStatus.OK
    assert foreign.status is CapabilityResultStatus.FAILED
    assert foreign.error == "branch not found"


async def test_fusion_compare_routes_bounded_candidates():
    capability = FusionCapability(_Service().fusion_orchestrator())
    result = await capability.invoke(
        _request(
            "task-a",
            "compare",
            proposals=[
                [{"capability_id": "fs", "arguments": {"operation": "read"}}],
                [{"capability_id": "fs", "arguments": {"operation": "list"}}],
            ],
        )
    )

    assert result.status is CapabilityResultStatus.OK
    assert '"candidate_count": 2' in result.output
    assert '"reality_mutated": false' in result.output


async def test_fusion_inspects_semantic_checkpoint_through_capability():
    capability = FusionCapability(_Service().fusion_orchestrator())
    result = await capability.invoke(
        _request(
            "task-a",
            "inspect_checkpoint",
            checkpoint_id="ckpt-a",
        )
    )

    assert result.status is CapabilityResultStatus.OK
    assert '"type": "semantic_state_checkpoint"' in result.output


async def test_fusion_releases_only_task_owned_checkpoint():
    capability = FusionCapability(_Service().fusion_orchestrator())

    own = await capability.invoke(
        _request(
            "task-a",
            "release_checkpoint",
            checkpoint_id="ckpt-a",
        )
    )
    foreign = await capability.invoke(
        _request(
            "task-b",
            "release_checkpoint",
            checkpoint_id="ckpt-a",
        )
    )

    assert own.status is CapabilityResultStatus.OK
    assert '"released": true' in own.output
    assert foreign.status is CapabilityResultStatus.FAILED
    assert foreign.error == "checkpoint not found"


def _validate_schema(args: dict, schema: dict) -> list[str]:
    """Minimal JSON Schema subset validator for additionalProperties=False."""
    errors = []
    if schema.get("type") != "object":
        return errors
    props = schema.get("properties") or {}
    for key in args:
        if key not in props and schema.get("additionalProperties") is False:
            errors.append(f"additional property {key!r} not permitted")
    for key, value in args.items():
        prop = props.get(key)
        if prop is None:
            continue
        if "enum" in prop and value not in prop["enum"]:
            errors.append(f"{key!r} must be one of {prop['enum']}")
        if prop.get("type") == "string" and not isinstance(value, str):
            errors.append(f"{key!r} must be a string")
        if prop.get("type") == "object" and not isinstance(value, dict):
            errors.append(f"{key!r} must be an object")
        if prop.get("type") == "array" and not isinstance(value, list):
            errors.append(f"{key!r} must be an array")
    return errors


async def test_model_valid_fusion_schema_covers_every_advertised_operation():
    """Every operation advertised in the fusion schema is invocable with
    schema-valid arguments, and no operation requires a blocked property."""
    descriptor = FusionCapability.descriptor
    schema = descriptor.input_schema
    operations = schema["properties"]["operation"]["enum"]
    assert operations, "descriptor must advertise operations"

    minimal_args_by_operation = {
        "run": {"proposal": [{"capability_id": "fs", "arguments": {}}]},
        "compare": {
            "proposals": [
                [{"capability_id": "fs", "arguments": {}}],
                [{"capability_id": "fs", "arguments": {}}],
            ]
        },
        "status": {"branch_id": "b"},
        "discard": {"branch_id": "b", "reason": "test"},
        "fork": {"after_event_sequence": 0},
        "checkpoint": {},
        "inspect_checkpoint": {"checkpoint_id": "c"},
        "release_checkpoint": {"checkpoint_id": "c"},
        "synthesize": {"branch_id": "b"},
    }
    for operation in operations:
        args = {"operation": operation, **minimal_args_by_operation.get(operation, {})}
        errors = _validate_schema(args, schema)
        assert not errors, f"operation {operation!r}: schema-invalid minimal args: {errors}"

    # oneOf constraints: each operation must match at least one branch
    one_of = schema.get("oneOf") or []
    assert one_of, "fusion schema must constrain operations via oneOf"
    for operation in operations:
        args = {"operation": operation, **minimal_args_by_operation.get(operation, {})}
        matched = False
        for branch in one_of:
            branch_props = branch.get("properties") or {}
            op_prop = branch_props.get("operation") or {}
            if op_prop.get("const") == operation or operation in (op_prop.get("enum") or []):
                required = branch.get("required") or []
                if all(key in args for key in required):
                    matched = True
                    break
        assert matched, f"operation {operation!r} does not satisfy any oneOf branch"


async def test_fusion_capability_uses_port_not_service():
    """Audit item 4: FusionCapability accepts a FusionOperationsPort, not AthenaService."""

    class _FusionPort:
        def __init__(self):
            self.shadow = _Shadow()

        async def compare(self, **kwargs):
            return {"status": "COMPLETED", "candidate_count": len(kwargs["proposals"])}

        async def fork_from_event(self, **kwargs):
            raise AssertionError("not called in this test")

        async def capture_checkpoint(self, **kwargs):
            raise AssertionError("not called in this test")

        async def select_candidate(self, **kwargs):
            raise AssertionError("not called in this test")

    capability = FusionCapability(_FusionPort())
    result = await capability.invoke(
        _request("task-a", "compare", proposals=[[{"capability_id": "fs"}], [{"capability_id": "fs"}]])
    )
    assert result.status is CapabilityResultStatus.OK
    assert '"candidate_count": 2' in result.output
