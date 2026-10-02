"""Service-owned completion-evidence obligation derivation and merge."""

from __future__ import annotations

from typing import Any

from athena.protocol.evidence import EvidenceObligation

__all__ = ["derive_evidence_obligation", "merge_evidence_obligations"]


def merge_evidence_obligations(
    persisted: EvidenceObligation | None,
    derived: EvidenceObligation | None,
) -> EvidenceObligation | None:
    """Strengthen two evidence obligations monotonically.

    Proof requirements OR; required resources union; kind restrictions
    intersect conservatively.  An empty ``allowed_kinds`` means all kinds, so
    a restriction survives only when both sides carry one.
    """

    def _empty(obligation: EvidenceObligation | None) -> bool:
        return obligation is None or (
            not obligation.allowed_kinds
            and not obligation.required_resource_ids
            and not obligation.causal_proof_required
            and not obligation.external_receipt_required
            and not obligation.unsatisfiable
        )

    if _empty(persisted):
        return None if _empty(derived) else derived
    if _empty(derived):
        return persisted
    assert persisted is not None and derived is not None
    if persisted.allowed_kinds and derived.allowed_kinds:
        allowed = persisted.allowed_kinds & derived.allowed_kinds
    else:
        allowed = persisted.allowed_kinds or derived.allowed_kinds
    return EvidenceObligation(
        allowed_kinds=frozenset(allowed),
        required_resource_ids=tuple(
            dict.fromkeys((*persisted.required_resource_ids, *derived.required_resource_ids))
        ),
        causal_proof_required=(persisted.causal_proof_required or derived.causal_proof_required),
        external_receipt_required=(
            persisted.external_receipt_required or derived.external_receipt_required
        ),
    )


def derive_evidence_obligation(
    *,
    work_class: Any,
    acceptance_criteria: tuple = (),
    mutation_mode: Any | None = None,
) -> EvidenceObligation:
    """Derive the typed completion-evidence contract at admission.

    Objective prose may inform the deterministic work class, but this typed
    obligation—not termination-time objective reinterpretation—is the
    completion authority for coding work.  Read-only tasks cannot require a
    causal mutation/process receipt; they still require qualifying execution
    evidence.
    """
    if getattr(work_class, "value", str(work_class)) == "non_coding":
        return EvidenceObligation()
    required_kinds = {"execution", "mutation", "artifact"}
    criteria = acceptance_criteria or ()
    if any(
        criterion.required
        and getattr(getattr(criterion, "verification", None), "type", None) is not None
        and str(getattr(criterion.verification, "type").value) == "capability_check"
        for criterion in criteria
    ):
        required_kinds.add("external_action")
    mutation_allowed = (
        mutation_mode is not None
        and getattr(mutation_mode, "value", str(mutation_mode)) != "read_only"
    )
    return EvidenceObligation(
        allowed_kinds=frozenset(required_kinds),
        causal_proof_required=mutation_allowed,
        external_receipt_required=False,
    )
