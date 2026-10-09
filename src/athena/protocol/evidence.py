"""Neutral completion-evidence obligation (audit item 9)."""

from __future__ import annotations

import enum
from dataclasses import dataclass
from typing import Any, Mapping

__all__ = [
    "CompletionProofMode",
    "DispatchReceipt",
    "EvidenceObligation",
    "WorkIntent",
    "stricter_completion_mode",
]


class CompletionProofMode(str, enum.Enum):
    """Explicit completion-proof authority for a typed task plan."""

    STATE_OR_EVIDENCE = "STATE_OR_EVIDENCE"
    EVIDENCE_REQUIRED = "EVIDENCE_REQUIRED"


def stricter_completion_mode(
    persisted: "CompletionProofMode | str | None",
    derived: "CompletionProofMode | str | None",
) -> CompletionProofMode:
    """Return the stricter of two completion-proof modes."""

    def _mode(value: "CompletionProofMode | str | None") -> CompletionProofMode:
        if value is None:
            return CompletionProofMode.EVIDENCE_REQUIRED
        if isinstance(value, CompletionProofMode):
            return value
        try:
            return CompletionProofMode(str(value))
        except ValueError:
            return CompletionProofMode.EVIDENCE_REQUIRED

    a, b = _mode(persisted), _mode(derived)
    order = {
        CompletionProofMode.STATE_OR_EVIDENCE: 0,
        CompletionProofMode.EVIDENCE_REQUIRED: 1,
    }
    return a if order[a] >= order[b] else b


class WorkIntent(str, enum.Enum):
    """Typed completion intent, independent of mutation isolation mode."""

    RESPONSE = "response"
    OBSERVATION = "observation"
    EXECUTION = "execution"
    MUTATION = "mutation"
    EXTERNAL_ACTION = "external_action"
    ARTIFACT = "artifact"


@dataclass(frozen=True)
class EvidenceObligation:
    """Neutral completion-evidence requirement (audit item 9).

    ``completion_proof_mode`` is explicit so termination cannot infer state-
    only semantics from absent causal/resource fields.  Empty allowed kinds
    still mean unrestricted evidence types.
    Termination checks these typed obligations against canonical WorkEvidence
    instead of re-interpreting the English objective. Intake initializes
    conservatively; the dispatcher/kernel refines from actual resolved
    capability effects and reality classification once work occurs.
    """

    allowed_kinds: frozenset[str] = frozenset()
    required_resource_ids: tuple[str, ...] = ()
    causal_proof_required: bool = False
    external_receipt_required: bool = False
    unsatisfiable: bool = False
    completion_proof_mode: CompletionProofMode = CompletionProofMode.EVIDENCE_REQUIRED

    def to_record(self) -> dict[str, Any]:
        """Return the lossless neutral record for this obligation."""
        return {
            "allowed_kinds": sorted(self.allowed_kinds),
            "required_resource_ids": list(self.required_resource_ids),
            "causal_proof_required": self.causal_proof_required,
            "external_receipt_required": self.external_receipt_required,
            "unsatisfiable": self.unsatisfiable,
            "completion_proof_mode": self.completion_proof_mode.value,
        }

    @classmethod
    def from_record(cls, raw: dict) -> "EvidenceObligation":
        return cls(
            allowed_kinds=frozenset(str(kind) for kind in raw.get("allowed_kinds") or ()),
            required_resource_ids=tuple(
                str(item) for item in raw.get("required_resource_ids") or ()
            ),
            causal_proof_required=bool(raw.get("causal_proof_required", False)),
            external_receipt_required=bool(raw.get("external_receipt_required", False)),
            unsatisfiable=bool(raw.get("unsatisfiable", False)),
            completion_proof_mode=CompletionProofMode(
                str(raw.get("completion_proof_mode") or "EVIDENCE_REQUIRED")
            ),
        )

    @property
    def requires_evidence(self) -> bool:
        """Whether this contract is a nonempty completion proof authority."""
        return (
            self.unsatisfiable
            or bool(self.allowed_kinds)
            or bool(self.required_resource_ids)
            or self.causal_proof_required
            or self.external_receipt_required
        )

    def satisfied_by(self, evidence) -> bool:
        """Check canonical WorkEvidence items against this obligation.

        Aggregate-set semantics: an empty ``allowed_kinds`` means all evidence
        kinds are eligible (not "skip the rest of the contract"). Causal proof,
        external receipt, and resource requirements are checked independently
        across the full eligible set: a mutation receipt plus a separate
        external receipt satisfies both dimensions without needing one item
        to carry every proof.
        """
        eligible = [
            item for item in evidence if not self.allowed_kinds or item.kind in self.allowed_kinds
        ]
        if self.unsatisfiable:
            return False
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
            observed: set[str] = set()
            for item in eligible:
                observed.update(str(r) for r in (getattr(item, "resources", ()) or ()))
            if not set(self.required_resource_ids).issubset(observed):
                return False
        return True


@dataclass(frozen=True)
class DispatchReceipt:
    """Versioned dispatcher proof for one capability invocation.

    ``metadata["dispatch_receipt"]`` is the authority for this result.  The
    dispatcher overwrites all fields in that envelope; capability metadata
    cannot forge them or opt out of the proof boundary by setting loose
    legacy keys.
    """

    call_id: str
    capability_id: str
    resolved_effects: tuple[str, ...] = ()
    resolved_resource_ids: tuple[str, ...] = ()
    execution_backend: str | None = None
    reality_disposition: str | None = None
    mutation_ref: str | None = None
    causal_ref: str | None = None
    external_receipt: str | None = None

    SCHEMA_VERSION = 1

    @classmethod
    def from_result_metadata(
        cls,
        *,
        call_id: str,
        capability_id: str,
        metadata: Mapping[str, Any] | None,
    ) -> "DispatchReceipt | None":
        """Build a typed receipt only from the dispatcher-owned envelope."""
        envelope = (metadata or {}).get("dispatch_receipt")
        if not isinstance(envelope, Mapping):
            return None
        if envelope.get("schema_version") != cls.SCHEMA_VERSION:
            return None
        # The envelope, not a result field, is the identity authority.  A
        # mismatched capability identity means the receipt is not valid for
        # this result and must fail closed.
        if str(envelope.get("call_id") or "") != str(call_id or ""):
            return None
        if str(envelope.get("capability_id") or "") != str(capability_id or ""):
            return None
        effects = envelope.get("resolved_effects") or ()
        resources = envelope.get("resolved_resource_ids") or ()
        if not isinstance(effects, (list, tuple)) or not isinstance(resources, (list, tuple)):
            return None
        mutation = envelope.get("mutation_ref")
        causal = envelope.get("causal_ref")
        external = envelope.get("external_receipt")
        return cls(
            call_id=str(call_id or ""),
            capability_id=str(capability_id or ""),
            resolved_effects=tuple(str(item) for item in effects if str(item)),
            resolved_resource_ids=tuple(str(item) for item in resources if str(item)),
            execution_backend=str(envelope["execution_backend"])
            if envelope.get("execution_backend")
            else None,
            reality_disposition=(
                str(envelope["reality_disposition"])
                if envelope.get("reality_disposition")
                else None
            ),
            mutation_ref=str(mutation) if mutation else None,
            causal_ref=str(causal) if causal else None,
            external_receipt=str(external) if external else None,
        )

    def to_record(self) -> dict[str, Any]:
        """Canonical receipt envelope used by result metadata."""
        return {
            "schema_version": self.SCHEMA_VERSION,
            "call_id": self.call_id,
            "capability_id": self.capability_id,
            "resolved_effects": list(self.resolved_effects),
            "resolved_resource_ids": list(self.resolved_resource_ids),
            "execution_backend": self.execution_backend,
            "reality_disposition": self.reality_disposition,
            "mutation_ref": self.mutation_ref,
            "causal_ref": self.causal_ref,
            "external_receipt": self.external_receipt,
        }

    def qualifies_as_work_evidence(self) -> bool:
        """Whether this receipt carries a work boundary crossed by dispatch."""
        effects = {effect.casefold() for effect in self.resolved_effects}
        return bool(
            effects
            & {
                "read_local",
                "network_read",
                "secret_read",
                "computer_input",
                "financial",
                "privileged",
                "write_local",
                "delete",
                "network_write",
                "external_message",
                "external_publish",
                "execute",
                "spawn_process",
            }
            or self.mutation_ref
            or self.causal_ref
            or self.external_receipt
            or self.resolved_resource_ids
        )
