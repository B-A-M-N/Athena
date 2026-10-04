"""Service-owned completion-evidence obligation derivation and merge."""

from __future__ import annotations

from typing import Any

from athena.protocol.evidence import (
    CompletionProofMode,
    EvidenceObligation,
    stricter_completion_mode,
)

__all__ = ["derive_evidence_obligation", "merge_evidence_obligations"]


def merge_evidence_obligations(
    persisted: EvidenceObligation | None,
    derived: EvidenceObligation | None,
) -> EvidenceObligation | None:
    """Strengthen two evidence obligations monotonically.

    Proof requirements OR; required resources union; kind restrictions
    intersect conservatively.  An empty ``allowed_kinds`` means all kinds, so
    a restriction survives only when both sides carry one.  Two restricted
    sides with an empty intersection are explicitly impossible, never
    "unrestricted".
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
    both_restricted = bool(persisted.allowed_kinds and derived.allowed_kinds)
    allowed = (
        persisted.allowed_kinds & derived.allowed_kinds
        if both_restricted
        else persisted.allowed_kinds or derived.allowed_kinds
    )
    unsatisfiable = (
        persisted.unsatisfiable or derived.unsatisfiable or (both_restricted and not allowed)
    )
    return EvidenceObligation(
        allowed_kinds=frozenset(allowed),
        required_resource_ids=tuple(
            dict.fromkeys((*persisted.required_resource_ids, *derived.required_resource_ids))
        ),
        causal_proof_required=(persisted.causal_proof_required or derived.causal_proof_required),
        external_receipt_required=(
            persisted.external_receipt_required or derived.external_receipt_required
        ),
        unsatisfiable=unsatisfiable,
        completion_proof_mode=stricter_completion_mode(
            persisted.completion_proof_mode,
            derived.completion_proof_mode,
        ),
    )


def derive_evidence_obligation(
    *,
    work_class: Any,
    acceptance_criteria: tuple = (),
    work_intent: Any | None = None,
) -> EvidenceObligation:
    """Derive the typed completion-evidence contract at admission.

    Completion proof follows the requested outcome (``work_intent``), not the
    workspace isolation floor. ``mutation_mode`` describes where effects are
    allowed to land; it never defines what must be proven to finish.
    """
    if getattr(work_class, "value", str(work_class)) == "non_coding":
        intent = _intent_value(work_intent)
        if intent == "RESPONSE":
            return EvidenceObligation(completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE)
        required_kinds = {"execution", "mutation", "artifact"}
        criteria = acceptance_criteria or ()
        if _has_capability_check(criteria):
            required_kinds.add("external_action")
        return _intent_obligation(intent, frozenset(required_kinds))
    criteria = acceptance_criteria or ()
    required_kinds = {"execution", "mutation", "artifact"}
    if _has_capability_check(criteria):
        required_kinds.add("external_action")
    return _intent_obligation(_intent_value(work_intent), frozenset(required_kinds))


def _has_capability_check(criteria: Any) -> bool:
    """Whether any required criterion is verified by a capability check.

    Such a criterion proves an external action ran, so the obligation gains
    ``external_action`` rather than relying on execution or mutation evidence.
    """
    for criterion in criteria or ():
        if not getattr(criterion, "required", False):
            continue
        verification = getattr(criterion, "verification", None)
        kind = getattr(verification, "type", None)
        if kind is not None and str(getattr(kind, "value", kind)) == "capability_check":
            return True
    return False


def _intent_value(work_intent: Any | None) -> str:
    return str(getattr(work_intent, "value", work_intent) or "response").upper()


def _intent_obligation(intent: str, kinds: frozenset[str]) -> EvidenceObligation:
    """Map typed completion intent to evidence kinds and proof mode."""
    if intent == "RESPONSE":
        return EvidenceObligation(completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE)
    if intent == "OBSERVATION":
        return EvidenceObligation(
            allowed_kinds=frozenset({"observation", "artifact"}),
            completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE,
        )
    if intent == "EXECUTION":
        return EvidenceObligation(
            allowed_kinds=frozenset({"execution"}),
            causal_proof_required=True,
        )
    if intent == "MUTATION":
        return EvidenceObligation(
            allowed_kinds=frozenset({"mutation"}),
            causal_proof_required=True,
        )
    if intent == "EXTERNAL_ACTION":
        return EvidenceObligation(
            allowed_kinds=frozenset({"external_action"}),
            external_receipt_required=True,
        )
    if intent == "ARTIFACT":
        return EvidenceObligation(
            allowed_kinds=frozenset({"artifact"}),
            completion_proof_mode=CompletionProofMode.STATE_OR_EVIDENCE,
        )
    return EvidenceObligation(allowed_kinds=kinds)
