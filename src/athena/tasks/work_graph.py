"""Structured long-horizon work state subordinate to ``AgentKernel``."""

from __future__ import annotations

import hashlib
import json
import enum
from dataclasses import asdict, dataclass, field, replace as dataclass_replace
from typing import Any, Protocol

__all__ = [
    "EvidenceRef",
    "WorkGraphError",
    "WorkNode",
    "WorkNodeStatus",
    "TaskWorkGraph",
]


class WorkNodeStatus(str, enum.Enum):
    """Explicit node lifecycle (audit item 8)."""

    PENDING = "PENDING"
    IN_PROGRESS = "IN_PROGRESS"
    VERIFIED = "VERIFIED"
    FAILED = "FAILED"
    BLOCKED = "BLOCKED"
    STALE = "STALE"

    @classmethod
    def transitions(cls) -> dict[str, frozenset[str]]:
        """Valid transitions from each state."""
        return {
            cls.PENDING.value: frozenset({cls.IN_PROGRESS.value, cls.BLOCKED.value}),
            cls.IN_PROGRESS.value: frozenset(
                {cls.IN_PROGRESS.value, cls.VERIFIED.value, cls.FAILED.value, cls.BLOCKED.value}
            ),
            cls.VERIFIED.value: frozenset({cls.STALE.value}),
            cls.FAILED.value: frozenset({cls.IN_PROGRESS.value}),
            cls.BLOCKED.value: frozenset({cls.IN_PROGRESS.value}),
            cls.STALE.value: frozenset({cls.IN_PROGRESS.value}),
        }


@dataclass(frozen=True)
class EvidenceRef:
    """Typed proof reference (audit item 8).

    Replaces raw evidence strings. A node transitions to VERIFIED only when
    resolved verification receipts (or a verification service confirmation)
    supply the required evidence obligations.
    """

    source_kind: str  # "verification_receipt" | "capability_result" | "external_receipt" | ...
    source_id: str
    revision: str | None = None
    digest: str | None = None
    task_id: str | None = None
    # Serialized status is a projection/cache.  Resolver-backed graphs ignore
    # it; unresolver-backed graphs retain the kernel-issued revision/digest
    # contract for round-trip identity.
    verification_status: str = "VERIFIED"

    def to_record(self) -> dict[str, Any]:
        return {
            "source_kind": self.source_kind,
            "source_id": self.source_id,
            **({"revision": self.revision} if self.revision else {}),
            **({"digest": self.digest} if self.digest else {}),
            **({"task_id": self.task_id} if self.task_id else {}),
            "verification_status": self.verification_status,
        }

    @classmethod
    def from_record(cls, data: dict[str, Any]) -> "EvidenceRef":
        return cls(
            source_kind=str(data.get("source_kind") or ""),
            source_id=str(data.get("source_id") or ""),
            revision=data.get("revision"),
            digest=data.get("digest"),
            task_id=data.get("task_id"),
            verification_status=str(data.get("verification_status") or "VERIFIED"),
        )


class WorkGraphError(ValueError):
    """A graph record is inconsistent and cannot be used as durable state."""


@dataclass(frozen=True)
class WorkNode:
    node_id: str
    kind: str
    title: str
    status: WorkNodeStatus = WorkNodeStatus.PENDING
    dependencies: tuple[str, ...] = ()
    acceptance_criteria: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    checkpoint_id: str | None = None
    diagnosis: str | None = None
    failure_fingerprint: str | None = None
    activated: bool = False
    evidence_refs: tuple[EvidenceRef, ...] = ()

    def to_record(self) -> dict[str, Any]:
        record = asdict(self)
        record["status"] = (
            self.status.value if isinstance(self.status, WorkNodeStatus) else str(self.status)
        )
        for key in ("dependencies", "acceptance_criteria", "evidence", "assumptions"):
            record[key] = list(record[key])
        record["evidence_refs"] = [
            ref.to_record() if isinstance(ref, EvidenceRef) else dict(ref)
            for ref in self.evidence_refs
        ]
        return record

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "WorkNode":
        raw_status = str(record.get("status") or "PENDING")
        try:
            status = WorkNodeStatus(raw_status)
        except ValueError:
            raise WorkGraphError(f"unknown work node status: {raw_status!r}")
        refs: list[EvidenceRef] = []
        for raw_ref in record.get("evidence_refs") or ():
            if isinstance(raw_ref, EvidenceRef):
                refs.append(raw_ref)
            elif isinstance(raw_ref, dict):
                ref = EvidenceRef.from_record(raw_ref)
                if not ref.source_kind or not ref.source_id:
                    raise WorkGraphError(
                        f"evidence reference for {record.get('node_id')!r} is malformed"
                    )
                refs.append(ref)
            else:
                raise WorkGraphError(
                    f"evidence reference for {record.get('node_id')!r} must be an object"
                )
        return cls(
            node_id=str(record["node_id"]),
            kind=str(record["kind"]),
            title=str(record["title"]),
            status=status,
            dependencies=tuple(str(value) for value in record.get("dependencies") or ()),
            acceptance_criteria=tuple(
                str(value) for value in record.get("acceptance_criteria") or ()
            ),
            evidence=tuple(str(value) for value in record.get("evidence") or ()),
            assumptions=tuple(str(value) for value in record.get("assumptions") or ()),
            checkpoint_id=record.get("checkpoint_id"),
            diagnosis=record.get("diagnosis"),
            failure_fingerprint=record.get("failure_fingerprint"),
            activated=bool(record.get("activated", False)),
            evidence_refs=tuple(refs),
        )


class EvidenceResolutionPort(Protocol):
    """Authoritative evidence resolution; serialized status is not proof."""

    def resolve(self, ref: EvidenceRef) -> str:
        """Return the current verification status for one typed evidence ref."""
        ...


@dataclass
class TaskWorkGraph:
    task_id: str
    revision: int = 0
    nodes: dict[str, WorkNode] = field(default_factory=dict)
    # Optional authoritative resolver. When present, ``_validate()`` and
    # ``stale_for_evidence_revision()`` consult it rather than trusting
    # serialized ``verification_status``.
    evidence_resolver: EvidenceResolutionPort | None = field(default=None, repr=False)

    def initialize(self, *, objective: str, acceptance_criteria: tuple[str, ...]) -> None:
        if self.nodes:
            return
        self.nodes["objective"] = WorkNode(
            node_id="objective",
            kind="objective",
            title=objective,
            acceptance_criteria=acceptance_criteria,
        )
        self.revision += 1

    def add_milestone(
        self,
        node_id: str,
        *,
        title: str,
        dependencies: tuple[str, ...] = (),
        acceptance_criteria: tuple[str, ...] = (),
        evidence: tuple[str, ...] = (),
        assumptions: tuple[str, ...] = (),
        checkpoint_id: str | None = None,
    ) -> WorkNode:
        if node_id in self.nodes:
            raise WorkGraphError(f"work node {node_id!r} already exists")
        unknown = set(dependencies) - set(self.nodes)
        if unknown:
            raise WorkGraphError(f"unknown work dependencies: {sorted(unknown)}")
        node = WorkNode(
            node_id=node_id,
            kind="milestone",
            title=title,
            dependencies=tuple(dict.fromkeys(dependencies)),
            acceptance_criteria=acceptance_criteria,
            evidence=evidence,
            assumptions=assumptions,
            checkpoint_id=checkpoint_id,
        )
        self.nodes[node_id] = node
        self.revision += 1
        return node

    def activate(
        self,
        node_id: str,
        *,
        evidence: tuple[str, ...] = (),
    ) -> WorkNode:
        """Mark a node selected for kernel-owned execution.

        Activation is separate from verification: selecting a milestone never
        proves that its acceptance criteria were met.
        """
        node = self.nodes.get(node_id)
        if node is None:
            raise WorkGraphError(f"unknown work node {node_id!r}")
        if node.status == WorkNodeStatus.VERIFIED:
            return node
        updated = dataclass_replace(
            node,
            status=WorkNodeStatus.IN_PROGRESS,
            evidence=tuple(dict.fromkeys((*node.evidence, *evidence))),
            activated=True,
        )
        self.nodes[node_id] = updated
        self.revision += 1
        return updated

    def update(
        self,
        node_id: str,
        *,
        status: str | WorkNodeStatus,
        evidence: tuple[str, ...] = (),
        diagnosis: str | None = None,
        checkpoint_id: str | None = None,
        evidence_refs: tuple[EvidenceRef, ...] = (),
    ) -> WorkNode:
        node = self.nodes.get(node_id)
        if node is None:
            raise WorkGraphError(f"unknown work node {node_id!r}")
        if isinstance(status, str):
            try:
                status = WorkNodeStatus(status)
            except ValueError:
                raise WorkGraphError(f"unknown work node status: {status!r}")

        allowed = WorkNodeStatus.transitions().get(node.status.value, frozenset())
        if status.value not in allowed:
            raise WorkGraphError(
                f"work node {node_id!r} cannot transition from {node.status.value} to {status.value}"
            )

        if status == WorkNodeStatus.VERIFIED and any(
            self.nodes[dependency].status != WorkNodeStatus.VERIFIED
            for dependency in node.dependencies
        ):
            raise WorkGraphError(f"work node {node_id!r} has unverified dependencies")
        if status == WorkNodeStatus.VERIFIED and not node.activated:
            raise WorkGraphError(f"work node {node_id!r} was not activated by the kernel")
        # VERIFIED requires resolved verification receipts, not raw strings.
        if status == WorkNodeStatus.VERIFIED:
            if not evidence_refs:
                raise WorkGraphError(
                    f"work node {node_id!r} requires resolved evidence references "
                    "to verify; raw evidence strings are not proof"
                )

            def _resolved_status(ref: EvidenceRef) -> str:
                if self.evidence_resolver is not None:
                    return self.evidence_resolver.resolve(ref)
                # Structured revision+digest metadata is not a resolver, but it
                # remains the graph's internal service boundary for checkpoint
                # receipts created by the kernel.  Restart re-proves VERIFIED.
                return (
                    "VERIFIED"
                    if ref.verification_status == "VERIFIED"
                    and bool(ref.digest)
                    and bool(ref.revision)
                    else "UNRESOLVED"
                )

            resolved: list[EvidenceRef] = []
            for ref in evidence_refs:
                if _resolved_status(ref) != "VERIFIED":
                    raise WorkGraphError(
                        f"work node {node_id!r} has unverified evidence: "
                        f"{[r.source_id for r in evidence_refs if _resolved_status(r) != 'VERIFIED']}"
                    )
                if ref.verification_status != "VERIFIED":
                    ref = dataclass_replace(ref, verification_status="VERIFIED")
                resolved.append(ref)
            evidence_refs = tuple(resolved)
        if status in {WorkNodeStatus.FAILED, WorkNodeStatus.BLOCKED} and not diagnosis:
            raise WorkGraphError(f"work node {node_id!r} requires a changed diagnosis")
        if status == WorkNodeStatus.IN_PROGRESS and node.status in {
            WorkNodeStatus.FAILED,
            WorkNodeStatus.BLOCKED,
            WorkNodeStatus.STALE,
        }:
            normalized = " ".join(str(diagnosis or "").casefold().split())
            previous = " ".join(str(node.diagnosis or "").casefold().split())
            if not normalized or normalized == previous:
                raise WorkGraphError(
                    f"work node {node_id!r} requires a materially changed diagnosis"
                )
        evidence_record = tuple(dict.fromkeys((*node.evidence, *evidence)))
        updated = dataclass_replace(
            node,
            status=status,
            evidence=evidence_record,
            diagnosis=diagnosis if diagnosis is not None else node.diagnosis,
            checkpoint_id=checkpoint_id or node.checkpoint_id,
            failure_fingerprint=(
                _failure_fingerprint(diagnosis)
                if status in {WorkNodeStatus.FAILED, WorkNodeStatus.BLOCKED}
                else None
            ),
            evidence_refs=tuple(evidence_refs) if evidence_refs else node.evidence_refs,
        )
        self.nodes[node_id] = updated
        self.revision += 1
        return updated

    def stale_for_evidence_revision(
        self,
        evidence_source_ids: tuple[str, ...],
        *,
        resolver: EvidenceResolutionPort | None = None,
    ) -> tuple[str, ...]:
        """Mark VERIFIED nodes STALE when a cited evidence source changes revision.

        When a resolver is supplied (or the graph has one), a node is stale
        when the authoritative resolver says the receipt is no longer
        current — serialized ``verification_status`` alone is not proof.
        """
        affected = set(evidence_source_ids)
        authority = resolver or self.evidence_resolver
        if not affected:
            return ()
        directly_stale: list[str] = []
        for node_id, node in self.nodes.items():
            if node.status != WorkNodeStatus.VERIFIED:
                continue
            for ref in node.evidence_refs:
                if ref.source_id not in affected:
                    continue
                if authority is not None and authority.resolve(ref) == "VERIFIED":
                    continue  # authoritative resolver still says current
                directly_stale.append(node_id)
                break
        if not directly_stale:
            return ()
        stale_set = set(directly_stale)
        changed = True
        while changed:
            changed = False
            for node_id, node in self.nodes.items():
                if (
                    node.status == WorkNodeStatus.VERIFIED
                    and set(node.dependencies) & stale_set
                    and node_id not in stale_set
                ):
                    stale_set.add(node_id)
                    changed = True
        newly_stale: list[str] = []
        for node_id in sorted(stale_set):
            node = self.nodes[node_id]
            if node.status == WorkNodeStatus.VERIFIED:
                updated = dataclass_replace(node, status=WorkNodeStatus.STALE)
                self.nodes[node_id] = updated
                self.revision += 1
                newly_stale.append(node_id)
        return tuple(newly_stale)

    def ready_nodes(self) -> tuple[WorkNode, ...]:
        return tuple(
            node
            for node in self.nodes.values()
            if node.kind != "objective"
            if node.status == WorkNodeStatus.PENDING
            and all(
                self.nodes[dependency].status == WorkNodeStatus.VERIFIED
                for dependency in node.dependencies
            )
        )

    def invalidation_set(self, invalidated: tuple[str, ...]) -> tuple[str, ...]:
        invalidated_ids = set(invalidated)
        changed = True
        while changed:
            changed = False
            for node in self.nodes.values():
                if (
                    node.status == WorkNodeStatus.VERIFIED
                    and set(node.dependencies) & invalidated_ids
                    and node.node_id not in invalidated_ids
                ):
                    invalidated_ids.add(node.node_id)
                    changed = True
        return tuple(sorted(invalidated_ids - set(invalidated)))

    def has_verified_nodes(self) -> bool:
        return any(node.status is WorkNodeStatus.VERIFIED for node in self.nodes.values())

    def to_record(self) -> dict[str, Any]:
        return {
            "schema_version": 2,
            "task_id": self.task_id,
            "revision": self.revision,
            "nodes": [self.nodes[key].to_record() for key in sorted(self.nodes)],
        }

    def digest(self) -> str:
        return hashlib.sha256(
            json.dumps(self.to_record(), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    @classmethod
    def from_record(
        cls,
        record: dict[str, Any],
        *,
        evidence_resolver: EvidenceResolutionPort | None = None,
    ) -> "TaskWorkGraph":
        schema_version = int(record.get("schema_version") or 0)
        if schema_version not in (1, 2):
            raise WorkGraphError(f"unsupported work graph schema version: {schema_version}")
        graph = cls(
            task_id=str(record["task_id"]),
            revision=int(record.get("revision") or 0),
            evidence_resolver=evidence_resolver,
        )
        for raw in record.get("nodes") or ():
            node = WorkNode.from_record(dict(raw))
            graph.nodes[node.node_id] = node
        graph._validate()
        return graph

    def _validate(self) -> None:
        for node in self.nodes.values():
            unknown = set(node.dependencies) - set(self.nodes)
            if unknown:
                raise WorkGraphError(f"unknown work dependencies: {sorted(unknown)}")
        self._assert_acyclic()
        self._validate_evidence()

    def _validate_evidence(self) -> None:
        """Reject VERIFIED nodes whose authoritative resolver disagrees."""
        if self.evidence_resolver is None:
            return
        for node in self.nodes.values():
            if node.status != WorkNodeStatus.VERIFIED:
                continue
            for ref in node.evidence_refs:
                if self.evidence_resolver.resolve(ref) != "VERIFIED":
                    raise WorkGraphError(
                        f"work node {node.node_id!r} cites evidence "
                        f"{ref.source_id!r} that is no longer verified"
                    )

    def _assert_acyclic(self) -> None:
        visited: set[str] = set()

        def visit(node_id: str, stack: tuple[str, ...]) -> None:
            if node_id in stack:
                raise WorkGraphError(f"cyclic work graph: {' -> '.join((*stack, node_id))}")
            if node_id in visited:
                return
            visited.add(node_id)
            for dependency in self.nodes[node_id].dependencies:
                visit(dependency, (*stack, node_id))

        for node_id in self.nodes:
            visit(node_id, ())


def _failure_fingerprint(diagnosis: str | None) -> str | None:
    if not diagnosis:
        return None
    return hashlib.sha256(diagnosis.casefold().encode()).hexdigest()[:24]
