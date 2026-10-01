"""Capability protocol.

Every model-requested external action MUST pass through:
CapabilityRegistry -> PolicyEngine -> Capability executor (INV-004).
Arguments MUST be schema-validated before policy evaluation.
"""

from __future__ import annotations

import asyncio
import enum
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from athena.protocol import identity
from athena.protocol.reality_semantics import RealitySemantics
from athena.protocol.tasks import (
    AutonomyLevel,
    CapabilityPolicy,
    ModelPolicy,
    ResourceBudget,
    WorkspaceSpec,
)


class EffectClass(str, enum.Enum):
    READ_LOCAL = "READ_LOCAL"
    WRITE_LOCAL = "WRITE_LOCAL"
    EXECUTE = "EXECUTE"
    SPAWN_PROCESS = "SPAWN_PROCESS"
    NETWORK_READ = "NETWORK_READ"
    NETWORK_WRITE = "NETWORK_WRITE"
    SECRET_READ = "SECRET_READ"
    DELETE = "DELETE"
    PRIVILEGED = "PRIVILEGED"
    EXTERNAL_MESSAGE = "EXTERNAL_MESSAGE"
    EXTERNAL_PUBLISH = "EXTERNAL_PUBLISH"
    COMPUTER_INPUT = "COMPUTER_INPUT"
    FINANCIAL = "FINANCIAL"


class CapabilityOrigin(str, enum.Enum):
    NATIVE = "native"
    GENERATED = "generated"
    MCP = "MCP"
    PLUGIN = "plugin"
    PROJECT = "project"
    REMOTE = "remote"


class ResourceClass(str, enum.Enum):
    """What kind of state a capability's resources live in (P1-23).

    Replaces the pathless-write capability-name exception list: policy asks
    "does this call touch FILESYSTEM resources?" instead of "is this
    capability_id on the magic allow-list?". A WRITE_LOCAL/DELETE call
    without a resolved path argument is structurally valid exactly when the
    capability operates on non-filesystem resources (STATE, SCHEDULE,
    DATABASE, ...) — those resources are addressed by identity, not by
    workspace path, so path containment does not apply to them.
    """

    FILESYSTEM = "FILESYSTEM"
    DATABASE = "DATABASE"
    STATE = "STATE"
    SCHEDULE = "SCHEDULE"
    WORKFLOW = "WORKFLOW"
    SYNTHESIS = "SYNTHESIS"
    MEMORY = "MEMORY"
    RESEARCH = "RESEARCH"
    NETWORK = "NETWORK"
    PROCESS = "PROCESS"
    SECRET = "SECRET"


class CapabilityRequestOrigin(str, enum.Enum):
    """Trust/provenance of a capability request."""

    MODEL = "model"
    USER_DIRECT = "user_direct"
    TRUSTED_ORCHESTRATION = "trusted_orchestration"
    SYSTEM = "system"
    # The acceptance verifier executing an operator-declared criterion in a
    # bounded verification environment. Distinct from SYSTEM (pure host
    # observation of task state) because it CAN execute — but only within
    # the verifier's restricted envelope: read-mostly, workspace-bound,
    # no secrets, no privilege, no external publication. Never
    # model-reachable, never a general ceiling bypass.
    SYSTEM_VERIFICATION = "system_verification"
    MCP = "mcp"
    GENERATED = "generated"
    REMOTE = "remote"


@dataclass(frozen=True)
class DispatchDirectives:
    """Internal controls supplied by trusted orchestration only.

    These values deliberately do not live on ``CapabilityRequest``.  A model
    request may describe an operation, but it must not be able to assert the
    revision it is authorized to mutate.  The dispatcher attaches directives
    to the invocation context after policy and routing have selected the
    executor.
    """

    expected_preimages: Mapping[str, str] = field(default_factory=dict)
    expected_modes: Mapping[str, int] = field(default_factory=dict)
    transaction_id: str | None = None
    reality_tier: str | None = None
    # Workflow execution identity is internal provenance. It binds a
    # suspended capability continuation back to the exact durable step that
    # created it without making the model-visible request an authority field.
    workflow_run_id: str | None = None
    workflow_step_id: str | None = None
    workflow_item_index: int | None = None
    workflow_execution_id: str | None = None
    # A workflow call may be suspended on one of its child steps.  These
    # orchestration fields let the child approval finish the exact outer
    # workflow call after approval, including after a restart.
    workflow_parent_call_id: str | None = None
    workflow_parent_capability_id: str | None = None
    workflow_id: str | None = None
    # Authority inherited from an already-authorized generated parent call.
    # These are dispatcher-created controls; model input cannot set them.
    inherited_effects: frozenset[EffectClass] = frozenset()
    inherited_capability_id: str | None = None
    # A durable operator approval for a trusted orchestration batch.  This is
    # intentionally not part of CapabilityRequest, so model input cannot
    # manufacture an approved commit.
    approval_id: str | None = None


class Availability(str, enum.Enum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    DISABLED = "disabled"


class CachePolicy(str, enum.Enum):
    """Explicit result-cache contract for a capability descriptor."""

    NONE = "none"
    TTL = "ttl"
    WORKSPACE_REVISION = "workspace_revision"
    CONTENT_ADDRESS = "content_address"


class RetryPolicy(str, enum.Enum):
    """Effect-aware retry contract (review item 22).

    READ_ONLY — safe to retry on transient failure (no persistent effect).
    IDEMPOTENT — safe to retry because the same operation on the same
                 resource is a no-op if already applied.
    COMPENSATED — retry requires a durable mutation receipt and a
                  compensation path; never blind-retry.
    NEVER — external writes, publications, messages, financial operations,
            dependency installs, and unknown-outcome operations.
    """

    READ_ONLY = "read_only"
    IDEMPOTENT = "idempotent"
    COMPENSATED = "compensated"
    NEVER = "never"


def _default_retry_policy(effects: frozenset[EffectClass]) -> RetryPolicy:
    """Derive the conservative default retry policy from declared effects.

    Pure reads and computes are retryable.  Local writes with a mutation
    receipt are IDEMPOTENT.  Everything else is NEVER.  The dispatcher never
    auto-retries COMPENSATED or NEVER operations; the caller must supply a
    durable receipt or an explicit idempotency key.
    """
    if effects <= {EffectClass.READ_LOCAL}:
        return RetryPolicy.READ_ONLY
    # Local write/execute/spawn are not generally idempotent. A descriptor
    # must explicitly declare IDEMPOTENT and own an operation-specific
    # key/receipt contract before the dispatcher will retry it.
    return RetryPolicy.NEVER


class ExternalEffectPhase(str, enum.Enum):
    """Lifecycle phases for effects that cannot be shadowed locally."""

    INSPECT = "inspect"
    PREPARE = "prepare"
    DRY_RUN = "dry_run"
    APPLY = "apply"
    VERIFY = "verify"
    COMPENSATE = "compensate"


@dataclass(frozen=True)
class ExternalEffectContract:
    """Declared lifecycle and proof contract for an external effect.

    This describes a capability's protocol; it does not grant authority. The
    dispatcher still evaluates the concrete effect and policy for every call.
    """

    phases: frozenset[ExternalEffectPhase] = frozenset()
    idempotency_required: bool = True
    reversible: bool = False
    compensatable: bool = False
    approval_floor: str = "ask"
    identity_fields: tuple[str, ...] = ()
    # Canonical identity resolver owned by the capability adapter. When
    # present, it replaces the generic field-based fallback for this
    # operation. Receives arguments (+ optional workspace) and returns str.
    identity_resolver: Any = None

    def __post_init__(self) -> None:
        normalized = frozenset(
            phase if isinstance(phase, ExternalEffectPhase) else ExternalEffectPhase(phase)
            for phase in self.phases
        )
        object.__setattr__(self, "phases", normalized)
        if self.approval_floor not in {"ask", "deny"}:
            raise ValueError("external effect approval_floor must be ask or deny")
        if ExternalEffectPhase.APPLY in normalized and not normalized & {
            ExternalEffectPhase.PREPARE,
            ExternalEffectPhase.DRY_RUN,
        }:
            raise ValueError("external apply contract requires prepare or dry_run support")
        if self.reversible and ExternalEffectPhase.COMPENSATE not in normalized:
            raise ValueError("reversible external effect contract requires compensate support")
        if self.compensatable and ExternalEffectPhase.COMPENSATE not in normalized:
            raise ValueError("compensatable external effect contract requires compensate support")

    def to_record(self) -> dict[str, Any]:
        return {
            "phases": sorted(phase.value for phase in self.phases),
            "idempotency_required": self.idempotency_required,
            "reversible": self.reversible,
            "compensatable": self.compensatable,
            "approval_floor": self.approval_floor,
            "identity_fields": list(self.identity_fields),
        }


@dataclass(frozen=True)
class ExternalEffectReceipt:
    """Durable identity and outcome for one external-effect transaction."""

    receipt_id: str
    transaction_id: str
    capability_id: str
    phase: ExternalEffectPhase
    status: str
    external_identity: str
    request_digest: str
    idempotency_key: str | None = None
    response: Mapping[str, Any] = field(default_factory=dict)
    error: str | None = None
    created_at: str | None = None
    updated_at: str | None = None

    def to_record(self) -> dict[str, Any]:
        return {
            "receipt_id": self.receipt_id,
            "transaction_id": self.transaction_id,
            "capability_id": self.capability_id,
            "phase": self.phase.value,
            "status": self.status,
            "external_identity": self.external_identity,
            "request_digest": self.request_digest,
            "idempotency_key": self.idempotency_key,
            "response": dict(self.response),
            "error": self.error,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


@dataclass(frozen=True)
class DispatchProvenance:
    """Invocation-scoped inference provenance for one dispatch round."""

    provider_profile_id: str | None = None
    model_id: str | None = None
    repair_mode: str | None = None


@dataclass(frozen=True)
class CapabilityDescriptor:
    id: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any] | None = None
    effects: frozenset[EffectClass] = frozenset()
    tags: frozenset[str] = frozenset()
    origin: CapabilityOrigin = CapabilityOrigin.NATIVE
    version: str = "1"
    availability: Availability = Availability.AVAILABLE
    operation_effects: Mapping[str, frozenset[EffectClass]] | None = None
    effect_resolver: Callable[[Mapping[str, Any]], frozenset[EffectClass]] | None = None
    cache_policy: CachePolicy = CachePolicy.NONE
    cache_ttl_seconds: float | None = None
    operation_cache_policies: Mapping[str, CachePolicy] | None = None
    cache_key_resolver: Callable[[Mapping[str, Any], WorkspaceSpec], str | None] | None = None
    resource_key_resolver: (
        Callable[[Mapping[str, Any], WorkspaceSpec], tuple[str, ...]] | None
    ) | None = None
    external_effects: Mapping[str, ExternalEffectContract] | None = None
    resources: frozenset[ResourceClass] | None = None
    retry_policy: RetryPolicy | None = None  # None = derive from effects
    # Per-operation retry policy override (audit item 7). When absent, the
    # exact resolved operation effects derive the policy instead of the
    # capability-wide envelope.
    operation_retry_policies: Mapping[str, RetryPolicy] | None = None
    # Executable per-operation retry resolver. Precedence over the static map.
    retry_policy_resolver: Callable[[Mapping[str, Any], frozenset[EffectClass] | None], RetryPolicy] | None = None
    # Original provider schema, when a remote integration exposes a richer
    # contract than Athena's execution validator currently understands.
    source_schema: Mapping[str, Any] | None = None
    # Descriptor-owned reality semantics (audit item 3). When present,
    # Reality uses these instead of capability-name vocabulary.
    reality_semantics: RealitySemantics | None = None

    def __post_init__(self) -> None:
        """Attach the native operation contract at descriptor creation.

        The compatibility map is only a migration source for the existing
        native descriptors; dispatch consumes the immutable contract stored on
        this descriptor. Third-party descriptors must provide their own map or
        remain simple, non-operation capabilities.
        """
        if isinstance(self.cache_policy, str):
            object.__setattr__(self, "cache_policy", CachePolicy(self.cache_policy))
        if self.operation_cache_policies is not None:
            object.__setattr__(
                self,
                "operation_cache_policies",
                {
                    str(operation): (
                        policy if isinstance(policy, CachePolicy) else CachePolicy(policy)
                    )
                    for operation, policy in self.operation_cache_policies.items()
                },
            )
        if self.external_effects is not None:
            object.__setattr__(
                self,
                "external_effects",
                {
                    str(operation): (
                        contract
                        if isinstance(contract, ExternalEffectContract)
                        else ExternalEffectContract(**dict(contract))
                    )
                    for operation, contract in self.external_effects.items()
                },
            )
        # Operation effects are supplied by the descriptor constructor. The
        # protocol layer must not discover implementation-owned mappings by
        # importing the capability package.

    def resolve_effects(self, arguments: Mapping[str, Any]) -> frozenset[EffectClass] | None:
        """Resolve exact operation effects, or ``None`` for simple contracts."""
        if self.effect_resolver is not None:
            effects = set(self.effect_resolver(arguments))
            outside = set(effects) - set(self.effects)
            if outside:
                raise ValueError(
                    "resolved effects exceed the descriptor envelope: "
                    + ", ".join(sorted(effect.value for effect in outside))
                )
            return frozenset(effects)
        if self.operation_effects is None:
            return None
        op = str(arguments.get("operation") or arguments.get("action") or "").lower()
        if op not in self.operation_effects:
            raise ValueError(f"operation {op!r} has no declared effect classification")
        effects = set(self.operation_effects[op])
        if self.id == "network" and op == "http":
            method = str(arguments.get("method") or "GET").upper()
            if method not in {"GET", "HEAD", "OPTIONS"}:
                effects.add(EffectClass.NETWORK_WRITE)
        outside = effects - set(self.effects)
        if outside:
            raise ValueError(
                f"operation {op!r} requires effects beyond the descriptor envelope: "
                + ", ".join(sorted(effect.value for effect in outside))
            )
        return frozenset(effects)

    def resolve_retry_policy(
        self,
        arguments: Mapping[str, Any] | None = None,
        resolved_effects: frozenset[EffectClass] | None = None,
    ) -> RetryPolicy:
        """Return the effective retry policy for the concrete operation.

        Precedence: explicit resolver → static per-operation policy → exact
        resolved operation effects → descriptor envelope. The capability-wide
        envelope is the last fallback, not the authority.
        """
        if self.retry_policy_resolver is not None:
            try:
                return self.retry_policy_resolver(arguments or {}, resolved_effects)
            except (TypeError, ValueError):
                pass
        # An explicit descriptor-wide policy is deliberate and wins over the
        # derived operation envelope.
        if self.retry_policy is not None:
            return self.retry_policy
        op = str(
            (arguments or {}).get("operation") or (arguments or {}).get("action") or ""
        ).lower()
        if self.operation_retry_policies is not None and op in self.operation_retry_policies:
            return self.operation_retry_policies[op]
        if resolved_effects is not None:
            return _default_retry_policy(resolved_effects)
        return _default_retry_policy(self.effects)

    def resolve_cache_policy(self, arguments: Mapping[str, Any]) -> CachePolicy:
        """Resolve cache semantics for an operation without guessing from effects."""
        if self.operation_cache_policies is None:
            return self.cache_policy
        operation = str(arguments.get("operation") or arguments.get("action") or "").lower()
        return self.operation_cache_policies.get(operation, CachePolicy.NONE)

    def resolve_resources(self) -> frozenset[ResourceClass]:
        """The resource classes this capability operates on (P1-23).

        Declared via the ``resources`` field when a capability's resources
        are non-filesystem (STATE, SCHEDULE, DATABASE, ...). Undeclared
        capabilities are inferred conservatively: a capability that can
        WRITE_LOCAL or DELETE is assumed FILESYSTEM (path containment
        applies); anything else is assumed to touch no governed resource
        class. The inference errs toward filesystem so path checks stay
        active until a descriptor declares otherwise.
        """
        if self.resources is not None:
            return self.resources
        if self.effects & {EffectClass.WRITE_LOCAL, EffectClass.DELETE}:
            return frozenset({ResourceClass.FILESYSTEM})
        return frozenset()

    def resolve_reality_semantics(
        self,
        arguments: Mapping[str, Any],
    ) -> RealitySemantics | None:
        """Return reality semantics for the concrete operation, if declared."""
        if self.reality_semantics is None:
            return None
        return self.reality_semantics.resolve(dict(arguments))

    def resolve_external_effect_contract(
        self,
        arguments: Mapping[str, Any],
    ) -> ExternalEffectContract | None:
        """Return the contract for the concrete operation, if declared."""
        if self.external_effects is None:
            return None
        operation = str(arguments.get("operation") or arguments.get("action") or "").lower()
        return self.external_effects.get(operation)

    def resolve_external_identity(
        self,
        arguments: Mapping[str, Any],
        workspace: WorkspaceSpec | None = None,
    ) -> str | None:
        """Derive the durable identity of a governed external transaction.

        ``external_identity`` may remain in a compatibility input schema as a
        caller-visible label, but it is never used for receipt authority or
        idempotency.  Identity is derived from the concrete target and the
        operation contract instead.
        """
        contract = self.resolve_external_effect_contract(arguments)
        if contract is None:
            return None
        operation = str(arguments.get("operation") or arguments.get("action") or "").lower()
        # A capability-owned resolver is the canonical identity authority.
        # The generic protocol layer does not know capability-specific IDs.
        if contract.identity_resolver is not None:
            try:
                return contract.identity_resolver(arguments, workspace)
            except (TypeError, ValueError):
                pass

        # Custom contracts remain deterministic without allowing callers to
        # select the durable key. Field order is contract-defined and values
        # are serialized canonically.
        values = {
            field: identity.canonical_identity_value(field, arguments.get(field))
            for field in contract.identity_fields
        }
        encoded = json.dumps(values, sort_keys=True, separators=(",", ":"))
        return f"{self.id}:{operation}:{encoded}"

    def to_record(self) -> dict[str, Any]:
        """Return the model/API-safe descriptor representation.

        ``effect_resolver`` is executable policy, not serializable model
        metadata.  Generic ``__dict__`` serialization used to expose it as
        an empty object, which made a dynamic descriptor look like it had a
        broken operation contract.  Publish the static envelope and whether
        operation effects are resolved dynamically instead.
        """
        record: dict[str, Any] = {
            "id": self.id,
            "description": self.description,
            "input_schema": self.input_schema,
            "output_schema": self.output_schema,
            "effects": sorted(effect.value for effect in self.effects),
            "tags": sorted(self.tags),
            "origin": self.origin.value,
            "version": self.version,
            "availability": self.availability.value,
        }
        if self.operation_effects is not None:
            record["operation_effects"] = {
                operation: sorted(effect.value for effect in effects)
                for operation, effects in self.operation_effects.items()
            }
        if self.resources is not None:
            record["resources"] = sorted(resource.value for resource in self.resources)
        record["retry_policy"] = self.resolve_retry_policy().value
        if self.operation_retry_policies is not None:
            record["operation_retry_policies"] = {
                op: policy.value for op, policy in self.operation_retry_policies.items()
            }
        if self.retry_policy_resolver is not None:
            record["dynamic_retry_policy"] = True
        if self.resource_key_resolver is not None:
            record["dynamic_resource_key"] = True
        if self.effect_resolver is not None:
            record["dynamic_effects"] = True
        record["cache_policy"] = self.cache_policy.value
        if self.cache_ttl_seconds is not None:
            record["cache_ttl_seconds"] = self.cache_ttl_seconds
        if self.operation_cache_policies is not None:
            record["operation_cache_policies"] = {
                operation: policy.value
                for operation, policy in self.operation_cache_policies.items()
            }
        if self.cache_key_resolver is not None:
            record["dynamic_cache_key"] = True
        if self.external_effects is not None:
            record["external_effects"] = {
                operation: contract.to_record()
                for operation, contract in self.external_effects.items()
            }
        if self.reality_semantics is not None:
            record["reality_semantics"] = {
                "workspace_binding": self.reality_semantics.workspace_binding,
                "opaque_execution": self.reality_semantics.opaque_execution,
                "reversible": self.reality_semantics.reversible,
                "environment_mutation": self.reality_semantics.environment_mutation,
                "verification_floor": self.reality_semantics.verification_floor,
                "dynamic": self.reality_semantics.operation_resolver is not None,
            }
        return record


@dataclass(frozen=True)
class CapabilityRequest:
    capability_id: str
    arguments: Mapping[str, Any]
    task_id: str | None
    session_id: str | None = None
    call_id: str = ""
    origin: CapabilityRequestOrigin = CapabilityRequestOrigin.MODEL
    candidate: Any = None
    # Host-owned task lineage. This is not model authority; it is copied from
    # the durable TaskSpec so capabilities can bind job/session continuity.
    metadata: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class InvocationContext:
    """Per-invocation execution scope for a capability call.

    Carries the CURRENT task's workspace so executors resolve paths (fs) and
    cwd (execute) against the task workspace, not a constructor-bound root
    (P0-8). Passed by the dispatcher to ``CapabilityExecutor.invoke``.
    """

    workspace: WorkspaceSpec
    task_id: str | None = None
    principal_id: str | None = None
    credentials: Mapping[str, Any] = field(default_factory=dict)
    execution_backend: str = "local"
    capability_policy: CapabilityPolicy | None = None
    model_policy: ModelPolicy | None = None
    resource_budget: ResourceBudget | None = None
    deadline: datetime | None = None
    runtime_remaining_s: float | None = None
    # Host-resolved candidate verification toolchain. This is internal
    # execution context, never model-controlled request data.
    verification_environment: Any = None
    # Internal marker for host-owned acceptance probes. It is never a
    # model-visible capability argument and gives execution an isolated
    # verification identity without weakening session ownership checks.
    verification_call: bool = False
    # Internal execution context only. This deliberately does not belong on
    # CapabilityRequest, where model-visible fields could be mistaken for
    # authority controls.
    autonomy: AutonomyLevel | str | None = None
    # Generated-tool composition is an internal execution chain, not model
    # input.  The dispatcher propagates it only across mediated host calls so
    # nested generated tools cannot recurse forever or hide a cycle.
    generated_call_depth: int = 0
    generated_call_chain: tuple[str, ...] = ()
    directives: DispatchDirectives = field(default_factory=DispatchDirectives)


class CapabilityResultStatus(str, enum.Enum):
    OK = "ok"
    FAILED = "failed"
    CANCELLED = "cancelled"


@dataclass(frozen=True)
class CapabilityResult:
    call_id: str
    capability_id: str
    status: CapabilityResultStatus
    output: str = ""
    error: str | None = None
    ref_uri: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)

    @classmethod
    def failure(
        cls,
        request: "CapabilityRequest",
        failure: "CapabilityFailure",
        *,
        output: str = "",
        ref_uri: str | None = None,
        metadata: Mapping[str, Any] | None = None,
    ) -> "CapabilityResult":
        """Construct the canonical FAILED result carrying typed failure metadata."""
        merged = dict(metadata or {})
        merged.update(failure.to_metadata())
        return cls(
            request.call_id,
            request.capability_id,
            CapabilityResultStatus.FAILED,
            output=output,
            error=failure.detail or failure.code.value,
            ref_uri=ref_uri,
            metadata=merged,
        )


class CapabilityFailureCode(str, enum.Enum):
    """Structured, model-unreachable failure taxonomy (review item 21)."""

    INVALID_INPUT = "invalid_input"
    NOT_FOUND = "not_found"
    PRECONDITION_FAILED = "precondition_failed"
    DOMAIN_REJECTED = "domain_rejected"
    ALREADY_EXISTS = "already_exists"
    UNSUPPORTED_OPERATION = "unsupported_operation"
    UNAVAILABLE = "unavailable"
    DEPENDENCY_UNAVAILABLE = "dependency_unavailable"
    POLICY_DENIED = "policy_denied"
    CONFLICT = "conflict"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"
    TRANSIENT_RUNTIME = "transient_runtime"
    PERMANENT_RUNTIME = "permanent_runtime"
    PERSISTENCE_FAILURE = "persistence_failure"
    EXTERNAL_OUTCOME_UNKNOWN = "external_outcome_unknown"
    VERIFICATION_FAILED = "verification_failed"


@dataclass(frozen=True)
class CapabilityFailure:
    """Structured capability failure record, not a string to parse."""

    code: CapabilityFailureCode
    detail: str = ""
    stage: str = ""
    retryable: bool = False
    outcome_known: bool = True
    operation: str = ""
    resource: str = ""

    def to_metadata(self) -> dict[str, Any]:
        return {
            "failure_code": self.code.value,
            "failure_detail": self.detail[:4096],
            "failure_stage": self.stage,
            "failure_retryable": self.retryable,
            "failure_outcome_known": self.outcome_known,
            "failure_operation": self.operation,
            "failure_resource": self.resource,
        }

    @classmethod
    def from_metadata(cls, metadata: Mapping[str, Any]) -> "CapabilityFailure | None":
        raw = metadata.get("failure_code")
        if not raw:
            return None
        try:
            code = CapabilityFailureCode(str(raw))
        except ValueError:
            return None
        return cls(
            code=code,
            detail=str(metadata.get("failure_detail") or ""),
            stage=str(metadata.get("failure_stage") or ""),
            retryable=bool(metadata.get("failure_retryable", False)),
            outcome_known=bool(metadata.get("failure_outcome_known", True)),
            operation=str(metadata.get("failure_operation") or ""),
            resource=str(metadata.get("failure_resource") or ""),
        )


# Codes that represent infrastructure/implementation health, not ordinary
# task failures. Only these should drive circuit-breaker state.
HEALTH_FAILURE_CODES = frozenset(
    {
        CapabilityFailureCode.UNAVAILABLE,
        CapabilityFailureCode.DEPENDENCY_UNAVAILABLE,
        CapabilityFailureCode.TIMEOUT,
        CapabilityFailureCode.TRANSIENT_RUNTIME,
        CapabilityFailureCode.PERSISTENCE_FAILURE,
        CapabilityFailureCode.EXTERNAL_OUTCOME_UNKNOWN,
    }
)


_RETRYABLE_FAILURE_CODES = frozenset(
    {
        CapabilityFailureCode.UNAVAILABLE,
        CapabilityFailureCode.DEPENDENCY_UNAVAILABLE,
        CapabilityFailureCode.TIMEOUT,
        CapabilityFailureCode.TRANSIENT_RUNTIME,
    }
)


def classify_exception_failure(
    exc: BaseException,
    *,
    descriptor: "CapabilityDescriptor | None" = None,
    operation: str = "",
    resource: str = "",
) -> CapabilityFailure:
    """Classify a capability exception into the protocol failure taxonomy."""
    detail = str(exc) or type(exc).__name__
    operation = operation or str((getattr(descriptor, "id", "") or ""))
    if isinstance(exc, (KeyboardInterrupt, SystemExit, asyncio.CancelledError)):
        return CapabilityFailure(
            code=CapabilityFailureCode.CANCELLED,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
            outcome_known=True,
            retryable=False,
        )
    if isinstance(exc, asyncio.TimeoutError):
        return CapabilityFailure(
            code=CapabilityFailureCode.TIMEOUT,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
            outcome_known=False,
            retryable=True,
        )
    if isinstance(exc, PermissionError):
        return CapabilityFailure(
            code=CapabilityFailureCode.DOMAIN_REJECTED,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
        )
    if isinstance(exc, FileNotFoundError):
        return CapabilityFailure(
            code=CapabilityFailureCode.NOT_FOUND,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
        )
    if isinstance(exc, (NotADirectoryError, IsADirectoryError)):
        return CapabilityFailure(
            code=CapabilityFailureCode.PRECONDITION_FAILED,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
        )
    if isinstance(exc, FileExistsError):
        return CapabilityFailure(
            code=CapabilityFailureCode.ALREADY_EXISTS,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
        )
    if isinstance(exc, (ConnectionError, TimeoutError, OSError)):
        return CapabilityFailure(
            code=CapabilityFailureCode.DEPENDENCY_UNAVAILABLE,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
            retryable=True,
        )
    if isinstance(exc, (AttributeError, TypeError, ValueError, KeyError, AssertionError)):
        return CapabilityFailure(
            code=CapabilityFailureCode.INVALID_INPUT,
            detail=detail,
            stage="invoke",
            operation=operation,
            resource=resource,
        )
    return CapabilityFailure(
        code=CapabilityFailureCode.TRANSIENT_RUNTIME,
        detail=detail,
        stage="invoke",
        operation=operation,
        resource=resource,
        retryable=True,
    )


class CapabilityExecutor(Protocol):
    descriptor: CapabilityDescriptor

    async def invoke(
        self,
        request: CapabilityRequest,
        *,
        output_accumulator: CapabilityOutputSink | None = None,
        context: InvocationContext | None = None,
    ) -> CapabilityResult: ...


class CapabilityInventory(Protocol):
    """Minimal global inventory surface needed by overlay consumers."""

    @property
    def generation(self) -> int: ...

    def executor_for(self, capability_id: str) -> CapabilityExecutor: ...

    def iter_executors(self) -> tuple[CapabilityExecutor, ...]: ...

    def list_descriptors(self) -> list[CapabilityDescriptor]: ...


class CapabilityOutputSink(Protocol):
    async def chunk(self, text: str, *, stream: str = "stdout") -> None: ...


class Capability(Protocol):
    descriptor: CapabilityDescriptor

    async def invoke(
        self,
        arguments: Mapping[str, Any],
        *,
        task: Any,
        ctx: Any,
    ) -> CapabilityResult: ...


__all__ = [
    "Availability",
    "CachePolicy",
    "RetryPolicy",
    "Capability",
    "CapabilityDescriptor",
    "CapabilityExecutor",
    "CapabilityInventory",
    "ExternalEffectContract",
    "RealitySemantics",
    "ExternalEffectPhase",
    "ExternalEffectReceipt",
    "CapabilityOrigin",
    "CapabilityOutputSink",
    "CapabilityRequest",
    "CapabilityRequestOrigin",
    "CapabilityResult",
    "CapabilityResultStatus",
    "EffectClass",
    "InvocationContext",
    "DispatchDirectives",
    "CapabilityFailure",
    "CapabilityFailureCode",
    "HEALTH_FAILURE_CODES",
]
