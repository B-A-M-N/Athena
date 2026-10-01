"""Descriptor-driven external-effect transaction derivation for workflows.

Owns the generic contract: any capability whose descriptor declares an
external-effect contract gets a durable transaction identity derived from
immutable run/step/item identity. No workflow code knows capability names.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.protocol.capabilities import CapabilityDescriptor
from athena.protocol.tasks import WorkspaceSpec
from athena.workflows.identity import canonical_hash

__all__ = ["workflow_external_transaction_id"]


def workflow_external_transaction_id(
    *,
    run_id: str,
    step_id: str,
    item_index: int,
    capability_id: str,
    arguments: Mapping[str, Any],
    workspace: WorkspaceSpec | None = None,
    descriptor: CapabilityDescriptor | None = None,
    resolver: Any = None,
) -> str | None:
    """Derive the durable transaction id for one workflow step item.

    When a descriptor is resolvable and declares an external-effect contract
    for the concrete operation, the id is derived from immutable identity.
    Returns ``None`` when the call is not an external effect.
    """
    if not capability_id:
        return None
    if descriptor is None and resolver is not None:
        try:
            descriptor = resolver(capability_id)
        except (KeyError, ValueError):
            descriptor = None
    if descriptor is None:
        return None
    contract = descriptor.resolve_external_effect_contract(arguments)
    if contract is None:
        return None
    external_identity = descriptor.resolve_external_identity(arguments, workspace)
    if external_identity is None:
        return None
    suffix = canonical_hash(
        {
            "run_id": run_id,
            "step_id": step_id,
            "item_index": int(item_index),
            "capability_id": capability_id,
            "external_identity": external_identity,
        }
    )[:32]
    return f"workflow-external-tx-{suffix}"


def external_transaction_id(
    dispatcher: Any,
    resolver: Any,
    run_id: str,
    step_id: str,
    item_index: int,
    capability_id: str,
    arguments: Mapping[str, Any],
    workspace: WorkspaceSpec | None = None,
) -> str | None:
    """Resolve the descriptor for this call and derive its transaction id."""
    descriptor = None
    registry = getattr(dispatcher, "registry", None)
    if registry is not None and capability_id:
        try:
            descriptor = registry.resolve(capability_id)
        except (KeyError, ValueError):
            descriptor = None
    return workflow_external_transaction_id(
        run_id=run_id,
        step_id=step_id,
        item_index=item_index,
        capability_id=capability_id,
        arguments=arguments,
        workspace=workspace,
        descriptor=descriptor,
        resolver=resolver,
    )
