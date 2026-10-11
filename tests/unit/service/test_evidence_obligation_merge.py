"""F03 regression: proof-mode semantics must survive obligation merging."""

from __future__ import annotations

from athena.protocol.evidence import CompletionProofMode, EvidenceObligation
from athena.service.evidence_obligation import merge_evidence_obligations


def test_state_or_evidence_mode_is_not_discarded():
    """An obligation whose only meaningful difference is STATE_OR_EVIDENCE
    proof mode must not be treated as empty and discarded."""
    persisted = EvidenceObligation(completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE)
    derived = EvidenceObligation(
        allowed_kinds=frozenset({"mutation"}),
        causal_proof_required=True,
    )
    merged = merge_evidence_obligations(persisted, derived)
    assert merged is not None
    assert merged.completion_proof_mode == CompletionProofMode.EVIDENCE_REQUIRED
    assert merged.causal_proof_required is True
    assert "mutation" in merged.allowed_kinds


def test_persisted_state_or_evidence_survives_empty_derived():
    """A persisted obligation with only STATE_OR_EVIDENCE proof mode must
    not be discarded when the derived obligation is default-empty."""
    persisted = EvidenceObligation(completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE)
    derived = EvidenceObligation()
    merged = merge_evidence_obligations(persisted, derived)
    assert merged is not None
    assert merged.completion_proof_mode == CompletionProofMode.STATE_OR_EVIDENCE


def test_both_state_or_evidence_merge_to_state_or_evidence():
    """Two obligations both carrying STATE_OR_EVIDENCE merge to that mode."""
    persisted = EvidenceObligation(completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE)
    derived = EvidenceObligation(completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE)
    merged = merge_evidence_obligations(persisted, derived)
    assert merged is not None
    assert merged.completion_proof_mode == CompletionProofMode.STATE_OR_EVIDENCE


def test_both_default_evidence_required_merge_to_default():
    """Two default EVIDENCE_REQUIRED obligations merge normally."""
    persisted = EvidenceObligation()
    derived = EvidenceObligation()
    merged = merge_evidence_obligations(persisted, derived)
    assert merged is None  # both are truly empty under the corrected semantics


def test_derived_state_or_evidence_survives_empty_persisted():
    """A derived obligation with only STATE_OR_EVIDENCE must not be discarded."""
    persisted = EvidenceObligation()
    derived = EvidenceObligation(completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE)
    merged = merge_evidence_obligations(persisted, derived)
    assert merged is not None
    assert merged.completion_proof_mode == CompletionProofMode.STATE_OR_EVIDENCE
