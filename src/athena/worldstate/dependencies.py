"""Typed claim dependency references (audit item 7).

A claim becomes stale when the evidence it depends on changes. General
world-state needs dependencies on more than filesystem paths: artifacts,
capability results, external receipts, research evidence, workflow runs,
and environment fingerprints are all legitimate dependency domains.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass

__all__ = ["DependencyKind", "DependencyRef"]


class DependencyKind(str, enum.Enum):
    WORKSPACE_PATH = "workspace_path"
    ARTIFACT = "artifact"
    CAPABILITY_RESULT = "capability_result"
    EXTERNAL_RECEIPT = "external_receipt"
    RESEARCH_EVIDENCE = "research_evidence"
    WORKFLOW_RUN = "workflow_run"
    ENVIRONMENT = "environment"
    DATABASE_RESOURCE = "database_resource"


@dataclass(frozen=True)
class DependencyRef:
    """One typed dependency with the revision/digest it was verified against."""

    kind: DependencyKind
    reference: str
    revision: str | None = None
    digest: str | None = None

    def to_record(self) -> dict:
        return {
            "kind": self.kind.value,
            "reference": self.reference,
            **({"revision": self.revision} if self.revision else {}),
            **({"digest": self.digest} if self.digest else {}),
        }

    @classmethod
    def from_record(cls, data: dict) -> "DependencyRef":
        return cls(
            kind=DependencyKind(str(data.get("kind") or DependencyKind.WORKSPACE_PATH.value)),
            reference=str(data.get("reference") or ""),
            revision=data.get("revision"),
            digest=data.get("digest"),
        )

    @classmethod
    def workspace_path(cls, path: str, revision: str | None = None) -> "DependencyRef":
        return cls(kind=DependencyKind.WORKSPACE_PATH, reference=path, revision=revision)

    @classmethod
    def artifact(cls, artifact_id: str, digest: str | None = None) -> "DependencyRef":
        return cls(kind=DependencyKind.ARTIFACT, reference=artifact_id, digest=digest)

    @classmethod
    def capability_result(cls, call_id: str, digest: str | None = None) -> "DependencyRef":
        return cls(kind=DependencyKind.CAPABILITY_RESULT, reference=call_id, digest=digest)

    @classmethod
    def external_receipt(cls, transaction_id: str) -> "DependencyRef":
        return cls(kind=DependencyKind.EXTERNAL_RECEIPT, reference=transaction_id)

    @classmethod
    def research_evidence(cls, evidence_id: str, digest: str | None = None) -> "DependencyRef":
        return cls(kind=DependencyKind.RESEARCH_EVIDENCE, reference=evidence_id, digest=digest)

    @classmethod
    def workflow_run(cls, run_id: str, revision: str | None = None) -> "DependencyRef":
        return cls(kind=DependencyKind.WORKFLOW_RUN, reference=run_id, revision=revision)

    @classmethod
    def environment(cls, fingerprint: str) -> "DependencyRef":
        return cls(kind=DependencyKind.ENVIRONMENT, reference=fingerprint)
