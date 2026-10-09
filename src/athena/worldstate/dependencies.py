"""Typed claim dependency references (audit item 7).

A claim becomes stale when the evidence it depends on changes. General
world-state needs dependencies on more than filesystem paths: artifacts,
capability results, external receipts, research evidence, workflow runs,
and environment fingerprints are all legitimate dependency domains.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass, field

__all__ = [
    "Claim",
    "ClaimStatus",
    "DependencyKind",
    "DependencyRef",
    "DependencyChange",
    "dependency_matches",
]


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


@dataclass(frozen=True)
class DependencyChange:
    """One observed dependency change (neutral invalidation input)."""

    kind: DependencyKind
    reference: str
    revision: str | None = None
    digest: str | None = None


def dependency_matches(ref: DependencyRef, change: DependencyChange) -> bool:
    """Whether one typed ref matches one observed dependency change.

    Kind/reference mismatch means unrelated. Workspace-path refs use prefix
    semantics. All version dimensions present on both records are compared;
    any known mismatch makes the dependency stale. When no version
    information is available on either side, the reported change itself is
    sufficient evidence of staleness (conservative).
    """
    if ref.kind != change.kind:
        return False
    if ref.kind == DependencyKind.WORKSPACE_PATH:
        pat = ref.reference
        if not pat or pat == "*":
            return True
        reference = change.reference
        if reference != pat and not reference.startswith(pat.rstrip("/") + "/"):
            return False
    elif ref.reference != change.reference:
        return False
    changed = False
    if change.revision is not None and ref.revision is not None:
        if ref.revision != change.revision:
            return True
        changed = True
    if change.digest is not None and ref.digest is not None:
        if ref.digest != change.digest:
            return True
        changed = True
    if changed:
        return False
    # Same or absent version dimensions: a reported change to the cited
    # reference invalidates conservatively.
    return True


class ClaimStatus:
    PENDING_OBSERVATION = "PENDING_OBSERVATION"
    VERIFIED = "VERIFIED"
    STALE = "STALE"
    CONTRADICTED = "CONTRADICTED"


@dataclass
class Claim:
    id: str
    task_id: str | None
    text: str
    status: str
    evidence: dict
    invalidated_by: list[dict] = field(default_factory=list)
    depends_on: tuple[DependencyRef, ...] = ()

    @property
    def depends_on_paths(self) -> tuple[str, ...]:
        """Compatibility view of workspace-path dependencies."""
        return tuple(
            ref.reference for ref in self.depends_on if ref.kind == DependencyKind.WORKSPACE_PATH
        )
