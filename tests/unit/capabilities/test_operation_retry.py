"""Operation-aware retry derives from exact effects, not the envelope (item 7)."""

from __future__ import annotations

from athena.protocol.capabilities import (
    CapabilityDescriptor,
    EffectClass,
    RetryPolicy,
)


def _descriptor(effects, operation_effects=None, **kwargs) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id="test_cap",
        description="test",
        input_schema={},
        effects=frozenset(effects),
        operation_effects=operation_effects,
        **kwargs,
    )


def test_envelope_mutation_read_operation_gets_read_only_retry():
    """A capability with mutation envelope but READ_LOCAL status can retry."""
    desc = _descriptor(
        {EffectClass.READ_LOCAL, EffectClass.WRITE_LOCAL},
        operation_effects={
            "status": frozenset({EffectClass.READ_LOCAL}),
            "write": frozenset({EffectClass.WRITE_LOCAL}),
        },
    )
    policy = desc.resolve_retry_policy(
        {"operation": "status"}, resolved_effects=frozenset({EffectClass.READ_LOCAL})
    )
    assert policy is RetryPolicy.READ_ONLY

    write_policy = desc.resolve_retry_policy(
        {"operation": "write"}, resolved_effects=frozenset({EffectClass.WRITE_LOCAL})
    )
    assert write_policy is RetryPolicy.NEVER


def test_explicit_retry_policy_wins_over_derived():
    desc = _descriptor(
        {EffectClass.WRITE_LOCAL},
        operation_effects={"write": frozenset({EffectClass.WRITE_LOCAL})},
        retry_policy=RetryPolicy.IDEMPOTENT,
    )
    assert desc.resolve_retry_policy({"operation": "write"}) is RetryPolicy.IDEMPOTENT


def test_operation_retry_policies_override_envelope():
    desc = _descriptor(
        {EffectClass.WRITE_LOCAL},
        operation_effects={"write": frozenset({EffectClass.WRITE_LOCAL})},
        operation_retry_policies={"write": RetryPolicy.IDEMPOTENT},
    )
    assert desc.resolve_retry_policy({"operation": "write"}) is RetryPolicy.IDEMPOTENT


def test_to_record_reflects_operation_aware_policy():
    desc = _descriptor(
        {EffectClass.READ_LOCAL, EffectClass.WRITE_LOCAL},
        operation_effects={
            "status": frozenset({EffectClass.READ_LOCAL}),
            "write": frozenset({EffectClass.WRITE_LOCAL}),
        },
        operation_retry_policies={"write": RetryPolicy.IDEMPOTENT},
    )
    record = desc.to_record()
    assert record["operation_retry_policies"]["write"] == "idempotent"
