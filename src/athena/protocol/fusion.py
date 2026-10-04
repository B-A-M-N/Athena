"""Neutral Fusion↔Synthesis branch materialization contract.

Owned by the protocol layer so capability adapters and the Fusion
orchestrator can share the typed request without creating a
capabilities→fusion package cycle.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field

__all__ = ["SynthesisFromBranchRequest", "TraceBundle"]


@dataclass(frozen=True)
class SynthesisFromBranchRequest:
    """Canonical branch evidence bundle routed to the synthesis authority.

    Fusion asks "this experiment worked; materialize this proven mechanism."
    The model supplies only the branch identity; the orchestrator derives
    the materializable spec from the branch's exact mutation trace,
    verification receipts, and environment fingerprint. The synthesis
    engine remains the sole authority on what gets created.
    """

    branch_id: str
    task_id: str
    mutations: tuple[dict, ...] = ()
    verification: tuple[dict, ...] = ()
    verification_certificate: dict = field(default_factory=dict)
    environment_fingerprint: str | None = None
    affected_resources: tuple[str, ...] = ()
    workspace_fingerprint: str | None = None
    # Immutable trace bundle carrying the exact proven call chain (item 9).
    trace: TraceBundle | None = None


@dataclass(frozen=True)
class TraceBundle:
    """Immutable evidence bundle for Fusion→Synthesis materialization.

    Contains the exact proof chain a branch established: ordered capability
    calls, sanitized arguments, result/receipt digests, mutations, affected
    resources, verification receipts/certificate digest, workspace and
    environment fingerprints, and a deterministic schema-versioned digest.
    """

    schema_version: int = 1
    branch_id: str = ""
    task_id: str = ""
    capability_calls: tuple[dict, ...] = ()
    mutations: tuple[dict, ...] = ()
    affected_resources: tuple[str, ...] = ()
    verification_receipts: tuple[dict, ...] = ()
    verification_certificate_digest: str = ""
    workspace_fingerprint: str = ""
    environment_fingerprint: str = ""

    def digest(self) -> str:
        """Deterministic content digest over canonical JSON."""
        payload = {
            "schema_version": self.schema_version,
            "branch_id": self.branch_id,
            "task_id": self.task_id,
            "capability_calls": [dict(c) for c in self.capability_calls],
            "mutations": [dict(m) for m in self.mutations],
            "affected_resources": list(self.affected_resources),
            "verification_receipts": [dict(v) for v in self.verification_receipts],
            "verification_certificate_digest": self.verification_certificate_digest,
            "workspace_fingerprint": self.workspace_fingerprint,
            "environment_fingerprint": self.environment_fingerprint,
        }
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(encoded.encode("utf-8")).hexdigest()

    def to_record(self) -> dict:
        return {
            "schema_version": self.schema_version,
            "branch_id": self.branch_id,
            "task_id": self.task_id,
            "capability_calls": [dict(c) for c in self.capability_calls],
            "mutations": [dict(m) for m in self.mutations],
            "affected_resources": list(self.affected_resources),
            "verification_receipts": [dict(v) for v in self.verification_receipts],
            "verification_certificate_digest": self.verification_certificate_digest,
            "workspace_fingerprint": self.workspace_fingerprint,
            "environment_fingerprint": self.environment_fingerprint,
            "bundle_digest": self.digest(),
        }

    @classmethod
    def from_record(cls, data: dict) -> "TraceBundle":
        schema_version = int(data.get("schema_version") or 1)
        if schema_version != 1:
            raise ValueError(f"unsupported TraceBundle schema version: {schema_version}")
        bundle = cls(
            schema_version=schema_version,
            branch_id=str(data.get("branch_id") or ""),
            task_id=str(data.get("task_id") or ""),
            capability_calls=tuple(dict(c) for c in data.get("capability_calls") or ()),
            mutations=tuple(dict(m) for m in data.get("mutations") or ()),
            affected_resources=tuple(str(r) for r in data.get("affected_resources") or ()),
            verification_receipts=tuple(dict(v) for v in data.get("verification_receipts") or ()),
            verification_certificate_digest=str(data.get("verification_certificate_digest") or ""),
            workspace_fingerprint=str(data.get("workspace_fingerprint") or ""),
            environment_fingerprint=str(data.get("environment_fingerprint") or ""),
        )
        provided_digest = str(data.get("bundle_digest") or "")
        if not provided_digest:
            raise ValueError("TraceBundle requires bundle_digest")
        if provided_digest != bundle.digest():
            raise ValueError("TraceBundle digest mismatch")
        return bundle
