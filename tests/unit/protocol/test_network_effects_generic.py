"""Protocol effect resolution must remain capability-ID independent."""

from __future__ import annotations

import inspect

from athena.protocol.capabilities import CapabilityDescriptor
from athena.protocol.capabilities import EffectClass


def test_resolve_effects_has_no_native_capability_id_special_case():
    source = inspect.getsource(CapabilityDescriptor.resolve_effects)
    assert "self.id ==" not in source
    assert '"network"' not in source


def test_synthetic_network_descriptor_resolves_http_method_effects():
    def resolver(arguments):
        operation = str(arguments.get("operation") or "").lower()
        if operation != "http":
            raise ValueError("unsupported operation")
        method = str(arguments.get("method") or "GET").upper()
        if method in {"GET", "HEAD", "OPTIONS"}:
            return {EffectClass.NETWORK_READ}
        return {EffectClass.NETWORK_READ, EffectClass.NETWORK_WRITE}

    descriptor = CapabilityDescriptor(
        id="acme.custom-http-adapter",
        description="Arbitrary capability ID must resolve generic HTTP effects.",
        input_schema={"type": "object"},
        effects=frozenset({EffectClass.NETWORK_READ, EffectClass.NETWORK_WRITE}),
        effect_resolver=resolver,
    )
    assert descriptor.resolve_effects({"operation": "http", "method": "GET"}) == frozenset(
        {EffectClass.NETWORK_READ}
    )
    assert descriptor.resolve_effects({"operation": "http", "method": "POST"}) == frozenset(
        {EffectClass.NETWORK_READ, EffectClass.NETWORK_WRITE}
    )
