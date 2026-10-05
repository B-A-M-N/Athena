"""Descriptor-owned reality semantics conformance (audit item 3)."""

from __future__ import annotations


from athena.protocol.capabilities import (
    CapabilityDescriptor,
    CapabilityRequest,
    EffectClass,
    RealitySemantics,
)
from athena.reality.request_risk import (
    is_opaque_execution,
    is_project_sensitive,
    is_workspace_bound,
)


def _descriptor(**kwargs) -> CapabilityDescriptor:
    defaults = dict(
        id="generic_new",
        description="synthetic capability",
        input_schema={"type": "object"},
        effects=frozenset({EffectClass.READ_LOCAL}),
    )
    defaults.update(kwargs)
    return CapabilityDescriptor(**defaults)


def _request(**kwargs) -> CapabilityRequest:
    defaults = dict(
        capability_id="generic_new",
        arguments={"operation": "mutate_resource"},
        task_id="t1",
    )
    defaults.update(kwargs)
    return CapabilityRequest(**defaults)


def test_descriptor_reality_semantics_decide_sensitivity():
    """A descriptor declaring project binding is sensitive regardless of name."""
    d = _descriptor(
        reality_semantics=RealitySemantics(workspace_binding="project"),
    )
    r = _request()
    assert is_project_sensitive(r, frozenset({EffectClass.READ_LOCAL}), d)
    assert is_workspace_bound(r, d)


def test_descriptor_unbound_semantics_skip_project_sensitivity():
    d = _descriptor(
        reality_semantics=RealitySemantics(workspace_binding="unbound"),
    )
    r = _request()
    assert not is_project_sensitive(r, frozenset({EffectClass.READ_LOCAL}), d)
    assert not is_workspace_bound(r, d)


def test_descriptor_opaque_execution_declared():
    d = _descriptor(
        effects=frozenset({EffectClass.EXECUTE}),
        reality_semantics=RealitySemantics(workspace_binding="project", opaque_execution=True),
    )
    r = _request()
    assert is_opaque_execution(r, frozenset({EffectClass.EXECUTE}), d)


def test_descriptor_non_opaque_execution_not_flagged():
    d = _descriptor(
        effects=frozenset({EffectClass.READ_LOCAL}),
        reality_semantics=RealitySemantics(workspace_binding="unbound"),
    )
    r = _request()
    assert not is_opaque_execution(r, frozenset({EffectClass.READ_LOCAL}), d)


def test_trusted_orchestration_exempt_from_opacity():
    d = _descriptor(
        effects=frozenset({EffectClass.EXECUTE}),
        reality_semantics=RealitySemantics(workspace_binding="project", opaque_execution=True),
    )
    from athena.protocol.capabilities import CapabilityRequestOrigin

    r = _request(origin=CapabilityRequestOrigin.TRUSTED_ORCHESTRATION)
    assert not is_opaque_execution(r, frozenset({EffectClass.EXECUTE}), d)


def test_legacy_vocabulary_still_works_without_semantics():
    """Compatibility fallback: descriptors without semantics use the
    existing vocabulary so no behavior changes during migration."""
    d = _descriptor(id="fs", effects=frozenset({EffectClass.WRITE_LOCAL}))
    r = _request(capability_id="fs", arguments={"operation": "write", "path": "a.txt"})
    assert is_project_sensitive(r, frozenset({EffectClass.WRITE_LOCAL}), d)


def test_command_text_grants_no_extra_independence():
    """An adversarially named command gains no extra proof authority (audit item 5)."""
    from athena.protocol.tasks import EvidenceAuthority, VerificationSpec, VerificationType
    from athena.reality.proof_identity import criterion_independence as _criterion_independence
    from athena.protocol.tasks import Criterion

    adversarial = Criterion(
        id="adversarial",
        description="looks authoritative by name",
        verification=VerificationSpec(
            type=VerificationType.COMMAND,
            command="release_acceptance_hidden.sh",
            evidence_authority=EvidenceAuthority.PROJECT_DERIVED,
        ),
        required=True,
    )
    ordinary = Criterion(
        id="ordinary",
        description="ordinary project check",
        verification=VerificationSpec(
            type=VerificationType.COMMAND,
            command="pytest",
            evidence_authority=EvidenceAuthority.PROJECT_DERIVED,
        ),
        required=True,
    )
    assert _criterion_independence(adversarial) == _criterion_independence(ordinary)

    # Only the explicit typed origin grants elevated authority.
    trusted = Criterion(
        id="trusted",
        description="service-issued acceptance proof",
        verification=VerificationSpec(
            type=VerificationType.COMMAND,
            command="anything.sh",
            evidence_authority=EvidenceAuthority.TRUSTED_ACCEPTANCE,
        ),
        required=True,
    )
    assert _criterion_independence(trusted) == "trusted_acceptance"


def _authority_criterion(command: str, authority: object) -> object:
    from athena.protocol.tasks import Criterion, VerificationSpec, VerificationType

    return Criterion(
        id="proof",
        description="authority test",
        verification=VerificationSpec(
            type=VerificationType.COMMAND,
            command=command,
            evidence_authority=authority,
        ),
    )


def test_command_text_has_zero_effect_on_independence():
    from athena.protocol.tasks import EvidenceAuthority
    from athena.reality.proof_identity import criterion_independence as _criterion_independence

    for command in ("pytest", "./scripts/release-check", "hidden_acceptance_test", "verify-release-artifacts"):
        assert _criterion_independence(_authority_criterion(command, EvidenceAuthority.PROJECT_DERIVED)) == "declared"


def test_only_typed_provenance_changes_independence():
    from athena.protocol.tasks import EvidenceAuthority
    from athena.reality.proof_identity import criterion_independence as _criterion_independence

    command = "./scripts/release-check"
    expected = {
        EvidenceAuthority.PROJECT_DERIVED: "declared",
        EvidenceAuthority.USER_DECLARED: "declared",
        EvidenceAuthority.OPERATOR_ASSERTION: "unproven",
        EvidenceAuthority.TRUSTED_ACCEPTANCE: "trusted_acceptance",
        EvidenceAuthority.EXTERNAL_EVIDENCE: "independent_external",
    }
    for authority, classification in expected.items():
        assert _criterion_independence(_authority_criterion(command, authority)) == classification
