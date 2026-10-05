"""Neutral proof-independence classification shared by Reality and Verification."""

from __future__ import annotations

from athena.protocol.tasks import Criterion, EvidenceAuthority, VerificationType

__all__ = ["criterion_independence"]


def criterion_independence(criterion: Criterion) -> str:
    """Classify proof independence from typed provenance, never command text.

    ``evidence_required`` is an explicit external-evidence obligation. Typed
    provenance is the only other authority: a command that merely mentions an
    acceptance/release gate remains ordinary declared proof, while an operator
    assertion is explicitly unproven.
    """
    if criterion.evidence_required:
        return "independent_external"
    verification = criterion.verification
    if verification is None or verification.type is VerificationType.MANUAL:
        return "unproven"
    authority = verification.evidence_authority
    if authority is EvidenceAuthority.TRUSTED_ACCEPTANCE:
        return "trusted_acceptance"
    if authority is EvidenceAuthority.EXTERNAL_EVIDENCE:
        return "independent_external"
    if authority is EvidenceAuthority.OPERATOR_ASSERTION:
        return "unproven"
    return "declared"
