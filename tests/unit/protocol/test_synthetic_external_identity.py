"""A synthetic external-effect capability uses its own resolver (item 8)."""

from __future__ import annotations

from athena.protocol.capabilities import (
    CapabilityDescriptor,
    CapabilityOrigin,
    EffectClass,
    ExternalEffectContract,
    ExternalEffectPhase,
)


def test_synthetic_capability_identity_uses_resolver():
    """A fifth external capability with custom canonicalization is generic."""

    def _custom_identity(arguments, workspace=None) -> str:
        target = str(arguments.get("target") or "")
        digest = str(arguments.get("payload_digest") or "")
        return f"custom::{target}::{digest}"

    descriptor = CapabilityDescriptor(
        id="synthetic_external",
        description="synthetic external effect",
        input_schema={},
        effects=frozenset({EffectClass.NETWORK_WRITE}),
        external_effects={
            "push": ExternalEffectContract(
                phases=frozenset(
                    {
                        ExternalEffectPhase.PREPARE,
                        ExternalEffectPhase.APPLY,
                        ExternalEffectPhase.VERIFY,
                    }
                ),
                identity_fields=("target", "payload_digest"),
                identity_resolver=_custom_identity,
            ),
        },
        origin=CapabilityOrigin.NATIVE,
    )
    identity = descriptor.resolve_external_identity(
        {"operation": "push", "target": "queue_1", "payload_digest": "abc123"}
    )
    assert identity == "custom::queue_1::abc123"


def test_generic_fallback_uses_identity_fields():
    """Without a resolver, the contract's identity_fields still canonicalize."""
    descriptor = CapabilityDescriptor(
        id="generic_external",
        description="generic external",
        input_schema={},
        effects=frozenset({EffectClass.NETWORK_WRITE}),
        external_effects={
            "push": ExternalEffectContract(
                phases=frozenset({ExternalEffectPhase.PREPARE, ExternalEffectPhase.APPLY}),
                identity_fields=("target",),
            ),
        },
        origin=CapabilityOrigin.NATIVE,
    )
    identity = descriptor.resolve_external_identity({"operation": "push", "target": "queue_2"})
    assert identity is not None
    assert "queue_2" in identity
    assert identity.startswith("generic_external:push:")


def test_built_in_ids_no_longer_in_protocol_layer():
    """The generic protocol layer no longer references network/service/database IDs."""
    import inspect
    from athena.protocol import capabilities

    source = inspect.getsource(capabilities.CapabilityDescriptor.resolve_external_identity)
    assert 'self.id == "network"' not in source
    assert 'self.id == "service"' not in source
    assert 'self.id == "database"' not in source
