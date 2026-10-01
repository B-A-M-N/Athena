"""Neutral completion-evidence obligation (audit item 9)."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["EvidenceObligation"]


@dataclass(frozen=True)
class EvidenceObligation:
    """Neutral completion-evidence requirement (audit item 9).

    Termination checks these typed obligations against canonical WorkEvidence
    instead of re-interpreting the English objective. Intake initializes
    conservatively; the dispatcher/kernel refines from actual resolved
    capability effects and reality classification once work occurs.
    """

    allowed_kinds: frozenset[str] = frozenset()
    required_resource_ids: tuple[str, ...] = ()
    causal_proof_required: bool = False
    external_receipt_required: bool = False

    @classmethod
    def from_record(cls, raw: dict) -> "EvidenceObligation":
        return cls(
            allowed_kinds=frozenset(str(kind) for kind in raw.get("allowed_kinds") or ()),
            required_resource_ids=tuple(str(item) for item in raw.get("required_resource_ids") or ()),
            causal_proof_required=bool(raw.get("causal_proof_required", False)),
            external_receipt_required=bool(raw.get("external_receipt_required", False)),
        )

    def satisfied_by(self, evidence) -> bool:
        """Check canonical WorkEvidence items against this obligation."""
        if not self.allowed_kinds:
            return bool(evidence)
        for item in evidence:
            if item.kind not in self.allowed_kinds:
                continue
            if self.causal_proof_required and not getattr(item, "mutation_ref", None):
                continue
            if self.external_receipt_required and not getattr(item, "external_receipt", None):
                continue
            if self.required_resource_ids:
                item_resources = set(getattr(item, "resources", ()) or ())
                if not item_resources.intersection(self.required_resource_ids):
                    continue
            return True
        return False
