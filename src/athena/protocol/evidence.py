"""Neutral completion-evidence obligation (audit item 9)."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["DispatchReceipt", "EvidenceObligation"]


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
        """Check canonical WorkEvidence items against this obligation.

        Aggregate-set semantics: an empty ``allowed_kinds`` means all evidence
        kinds are eligible (not "skip the rest of the contract"). Causal proof,
        external receipt, and resource requirements are checked independently
        across the full eligible set — a mutation receipt plus a separate
        external receipt satisfies both dimensions without needing one item
        to carry every proof.
        """
        eligible = [
            item for item in evidence
            if not self.allowed_kinds or item.kind in self.allowed_kinds
        ]
        if not eligible:
            return False
        if self.causal_proof_required:
            has_causal = any(
                getattr(item, "mutation_ref", None) or getattr(item, "causal_ref", None)
                for item in eligible
            )
            if not has_causal:
                return False
        if self.external_receipt_required:
            if not any(getattr(item, "external_receipt", None) for item in eligible):
                return False
        if self.required_resource_ids:
            observed = set()
            for item in eligible:
                observed.update(str(r) for r in (getattr(item, "resources", ()) or ()))
            if not set(self.required_resource_ids).issubset(observed):
                return False
        return True


@dataclass(frozen=True)
class DispatchReceipt:
    """Authoritative dispatcher proof for one successful capability call.

    The canonical dispatcher stamps resolved effects, resolved resource
    identities, mutation, external receipt, call, and capability identity
    onto this typed contract.  Downstream evidence classification consumes
    the receipt rather than reverse-engineering from capability names or
    operation strings.
    """

    call_id: str
    capability_id: str
    resolved_effects: tuple[str, ...] = ()
    resolved_resource_ids: tuple[str, ...] = ()
    mutation_ref: str | None = None
    external_receipt: str | None = None

    @classmethod
    def from_result_metadata(
        cls,
        *,
        call_id: str,
        capability_id: str,
        metadata: dict | None,
    ) -> "DispatchReceipt | None":
        """Build the typed receipt from canonical dispatcher metadata.

        Returns None when the metadata does not carry the authoritative
        resolved-effects stamp (i.e. this was not a canonical dispatch).
        """
        metadata = dict(metadata or {})
        effects = metadata.get("resolved_effects")
        if effects is None:
            return None
        mutation = metadata.get("mutation")
        mutation_ref = None
        if isinstance(mutation, dict):
            mutation_ref = (
                str(mutation.get("mutation_id") or mutation.get("id") or "") or None
            )
        mutation_ref = (
            mutation_ref
            or str(metadata.get("mutation_ref") or metadata.get("mutation_id") or "")
            or None
        )
        receipt = metadata.get("external_receipt") or metadata.get("receipt_id")
        return cls(
            call_id=str(call_id or ""),
            capability_id=str(capability_id or ""),
            resolved_effects=tuple(str(item) for item in effects if str(item)),
            resolved_resource_ids=tuple(
                str(item)
                for item in metadata.get("resolved_resource_ids") or ()
                if str(item)
            ),
            mutation_ref=mutation_ref,
            external_receipt=str(receipt) if receipt else None,
        )

    def qualifies_as_work_evidence(self) -> bool:
        """Whether this receipt carries a work boundary crossed by dispatch."""
        effects = {effect.casefold() for effect in self.resolved_effects}
        return bool(
            effects & {"write_local", "delete", "network_write", "external_message",
                       "external_publish", "execute", "spawn_process"}
            or self.mutation_ref
            or self.external_receipt
            or self.resolved_resource_ids
        )
