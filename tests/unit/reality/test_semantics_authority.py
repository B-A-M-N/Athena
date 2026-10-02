"""Regression evidence: descriptor RealitySemantics controls disposition.

The legacy operation-name vocabulary must never override explicit descriptor
semantics, and an unknown capability ID must still classify from semantics.
"""

from __future__ import annotations

from athena.protocol.capabilities import (
    CapabilityDescriptor,
    CapabilityOrigin,
    CapabilityRequest,
    EffectClass,
)
from athena.protocol.reality_semantics import RealitySemantics
from athena.reality.classification_operations import RealityRequestClassifier
from athena.protocol.reality import ExecutionDisposition


def _request(capability_id: str, operation: str = "write"):
    return CapabilityRequest(
        task_id="task_1",
        capability_id=capability_id,
        arguments={"operation": operation, "path": "/tmp/file.txt"},
    )


def _descriptor(capability_id: str, *, semantics: RealitySemantics | None) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id=capability_id,
        description="test descriptor",
        input_schema={},
        effects=frozenset({EffectClass.WRITE_LOCAL}),
        origin=CapabilityOrigin.NATIVE,
        reality_semantics=semantics,
    )


def test_unknown_id_descriptor_semantics_control_disposition():
    """An unknown capability ID classifies from descriptor semantics alone."""
    classifier = RealityRequestClassifier()
    request = _request("totally_unknown_capability", operation="irrelevant_op_name")
    descriptor = _descriptor(
        "totally_unknown_capability",
        semantics=RealitySemantics(
            workspace_binding="project",
            opaque_execution=False,
            reversible=True,
            environment_mutation=False,
        ),
    )
    result = classifier.classify(
        request,
        None,
        {EffectClass.WRITE_LOCAL},
        descriptor,
        workspace=None,
        checkpoint_available=False,
    )
    # The descriptor declared a reversible local mutation, not an opaque one;
    # the legacy ISOLATABLE_OPERATIONS veto cannot override it.
    assert result.disposition is not ExecutionDisposition.SPECULATIVE


def test_legacy_operation_name_cannot_override_explicit_semantics():
    """A familiar legacy operation name cannot reverse explicit semantics."""
    classifier = RealityRequestClassifier()
    request = _request("custom_cap", operation="write")
    # Declared IRREVERSIBLE + project binding: semantics say speculative.
    descriptor = _descriptor(
        "custom_cap",
        semantics=RealitySemantics(
            workspace_binding="project",
            opaque_execution=False,
            reversible=False,
            environment_mutation=False,
        ),
    )
    result = classifier.classify(
        request,
        None,
        {EffectClass.WRITE_LOCAL},
        descriptor,
        workspace=None,
        checkpoint_available=False,
    )
    assert result.disposition is ExecutionDisposition.SPECULATIVE


def test_semantics_reversible_tolerates_legacy_unknown_operation():
    """A reversible descriptor is honored even when the operation is unknown."""
    classifier = RealityRequestClassifier()
    request = _request("custom_cap", operation="not_in_legacy_table")
    descriptor = _descriptor(
        "custom_cap",
        semantics=RealitySemantics(
            workspace_binding="project",
            opaque_execution=False,
            reversible=True,
            environment_mutation=False,
        ),
    )
    result = classifier.classify(
        request,
        None,
        {EffectClass.WRITE_LOCAL},
        descriptor,
        workspace=None,
        checkpoint_available=False,
    )
    # Not opaque, not environment-mutating, and declared reversible: local.
    assert result.disposition is not ExecutionDisposition.SPECULATIVE


def test_environment_mutation_affects_facts_directly():
    """Descriptor environment_mutation is authoritative for environment effects."""
    classifier = RealityRequestClassifier()
    request = _request("custom_cap", operation="write")
    descriptor = _descriptor(
        "custom_cap",
        semantics=RealitySemantics(
            workspace_binding="project",
            opaque_execution=False,
            reversible=True,
            environment_mutation=True,
        ),
    )
    result = classifier.classify(
        request,
        None,
        {EffectClass.WRITE_LOCAL},
        descriptor,
        workspace=None,
        checkpoint_available=False,
    )
    assert result.disposition is ExecutionDisposition.SPECULATIVE
    assert "environment mutation is not workspace-local" in result.reasons


def test_verification_floor_is_wired_into_facts():
    """A descriptor's verification_floor reaches the classification output."""
    classifier = RealityRequestClassifier()
    request = _request("custom_cap", operation="write")
    descriptor = _descriptor(
        "custom_cap",
        semantics=RealitySemantics(
            workspace_binding="project",
            opaque_execution=False,
            reversible=True,
            environment_mutation=False,
            verification_floor="strong",
        ),
    )
    result = classifier.classify(
        request,
        None,
        {EffectClass.WRITE_LOCAL},
        descriptor,
        workspace=None,
        checkpoint_available=False,
    )
    assert result.verification == "strong"
