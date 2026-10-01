"""Deterministic request-risk predicates for :class:`RealityGate`.

The gate owns disposition and workspace routing. These predicates decide only
whether a concrete request can affect the project workspace or hide execution
behind an opaque runtime. Static vocabulary remains in ``sensitivity.py``.
"""

from __future__ import annotations

from athena.protocol.capabilities import (
    CapabilityDescriptor,
    CapabilityRequest,
    CapabilityRequestOrigin,
    EffectClass,
)
from athena.reality.sensitivity import (
    PROCESS_CAPABILITIES,
    PROJECT_CAPABILITIES,
    READ_ONLY_OPERATIONS,
)

__all__ = [
    "is_opaque_execution",
    "is_project_sensitive",
    "is_workspace_bound",
]


def is_project_sensitive(
    request: CapabilityRequest,
    effects,
    descriptor: CapabilityDescriptor,
) -> bool:
    """Classify mutation risk without relying on operation names alone."""
    args = request.arguments or {}
    operation = str(args.get("operation") or args.get("action") or "").casefold()
    effect_set = set(effects or ())

    # Descriptor-owned reality semantics are the canonical source. The
    # legacy vocabulary is a compatibility fallback for descriptors that
    # have not been migrated yet.
    semantics = descriptor.resolve_reality_semantics(request.arguments or {})
    if semantics is not None:
        if semantics.workspace_binding == "project":
            return True
        if semantics.workspace_binding == "unbound":
            return False
        if semantics.workspace_binding == "process":
            # Read-only is an explicit semantic property or exact effect set,
            # not inferred from "not opaque + not reversible + not mutating".
            return not _explicitly_read_only(semantics, effect_set)
        # fall through to the legacy vocabulary below when the binding is
        # unknown but other semantics exist.

    capability_id = str(request.capability_id)

    # Arbitrary process/code execution is opaque: it can rewrite a project
    # regardless of whether the source happens to contain a write command.
    if capability_id in PROCESS_CAPABILITIES:
        return operation not in READ_ONLY_OPERATIONS

    # Generated/project affordances execute code supplied by the task and
    # inherit the same boundary even when their declared envelope only
    # contains EXECUTE/READ_LOCAL.
    origin = getattr(descriptor.origin, "value", descriptor.origin)
    if origin in {"generated", "project", "user"} and (
        EffectClass.EXECUTE in effect_set
        or EffectClass.WRITE_LOCAL in effect_set
        or EffectClass.DELETE in effect_set
    ):
        return True

    if capability_id in PROJECT_CAPABILITIES:
        if operation in READ_ONLY_OPERATIONS:
            return False
        return bool(
            effect_set
            & {
                EffectClass.WRITE_LOCAL,
                EffectClass.DELETE,
                EffectClass.EXECUTE,
                EffectClass.SPAWN_PROCESS,
            }
        )

    # A native capability with an explicit local mutation contract is
    # project-sensitive unless it is clearly a read-only operation. This
    # keeps new mutation-capable capabilities safe by default.
    return (
        bool(effect_set & {EffectClass.WRITE_LOCAL, EffectClass.DELETE})
        and operation not in READ_ONLY_OPERATIONS
    )


def _explicitly_read_only(semantics, effect_set: set) -> bool:
    """Whether semantics or the exact resolved effects declare read-only.

    The absence of mutation flags does NOT prove read-only: a descriptor may
    be non-opaque, non-reversible, and non-mutating yet still write through
    a declared effect path. Read-only requires an explicit local-read-only
    effect set or a semantic statement.
    """
    mutation_effects = {EffectClass.WRITE_LOCAL, EffectClass.DELETE}
    if effect_set and not (effect_set & mutation_effects):
        # Exact resolved effects contain no local mutation classes: the
        # operation is observation-only by its declared envelope.
        return True
    # The legacy semantics vocabulary has no explicit read_only field;
    # the negative triple is not proof. Fall through to conservative.
    return False


def is_workspace_bound(
    request: CapabilityRequest,
    descriptor: CapabilityDescriptor,
) -> bool:
    semantics = descriptor.resolve_reality_semantics(request.arguments or {})
    if semantics is not None and semantics.workspace_binding != "unknown":
        return semantics.workspace_binding in {"project", "process"}
    capability_id = str(request.capability_id)
    if capability_id in PROJECT_CAPABILITIES | PROCESS_CAPABILITIES:
        return True
    origin = getattr(descriptor.origin, "value", descriptor.origin)
    return origin in {"generated", "project", "user"}


def is_opaque_execution(
    request: CapabilityRequest,
    effects,
    descriptor: CapabilityDescriptor,
) -> bool:
    """Whether arbitrary code may mutate the workspace undeclared.

    Opaque execution (shell, python, generated code, PTY) can perform
    writes/deletes that the effect descriptor does not express.  Such calls
    MUST enter the candidate path so the RealityGate can observe what actually
    mutated before any effect crosses into reality.  Reads and declared-path
    mutations are not opaque.
    """
    semantics = descriptor.resolve_reality_semantics(request.arguments or {})
    if semantics is not None:
        # Descriptor-owned semantics decide opacity; trusted orchestration
        # and verification remain exempt below.
        if semantics.opaque_execution:
            pass  # fall through to the trusted-origin check
        elif not (
            EffectClass.EXECUTE in set(effects or ())
            or EffectClass.SPAWN_PROCESS in set(effects or ())
        ):
            # The descriptor explicitly declares non-opaque and the effects
            # confirm no opaque execution class.
            return False

    capability_id = str(request.capability_id)
    effect_set = set(effects or ())
    origin = getattr(descriptor.origin, "value", descriptor.origin)
    if (
        capability_id in PROCESS_CAPABILITIES
        or EffectClass.EXECUTE in effect_set
        or EffectClass.SPAWN_PROCESS in effect_set
        or origin in {"generated", "project", "user"}
    ):
        # Trusted orchestration (fusion probes, commit plans) and the
        # acceptance verifier execute under their own authority envelope,
        # explicitly bound to the workspace they pass in — frequently the
        # shadow itself. Reclassifying them would hijack a probe aimed at
        # a candidate branch into a nested candidate and deadlock the
        # commit boundary. The opaque hazard is model-REACHABLE code:
        # MODEL, USER_DIRECT, GENERATED, MCP, REMOTE origins stay opaque.
        request_origin = getattr(request.origin, "value", request.origin)
        if request_origin in {
            CapabilityRequestOrigin.TRUSTED_ORCHESTRATION.value,
            CapabilityRequestOrigin.SYSTEM_VERIFICATION.value,
        }:
            return False
        return True
    return False
