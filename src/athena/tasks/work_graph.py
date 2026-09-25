"""Structured long-horizon work state subordinate to ``AgentKernel``."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any

__all__ = ["WorkNode", "TaskWorkGraph", "WorkGraphError"]


class WorkGraphError(ValueError):
    """A graph record is inconsistent and cannot be used as durable state."""


@dataclass(frozen=True)
class WorkNode:
    node_id: str
    kind: str
    title: str
    status: str = "PENDING"
    dependencies: tuple[str, ...] = ()
    acceptance_criteria: tuple[str, ...] = ()
    evidence: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()
    checkpoint_id: str | None = None
    diagnosis: str | None = None
    failure_fingerprint: str | None = None
    activated: bool = False

    def to_record(self) -> dict[str, Any]:
        record = asdict(self)
        for key in ("dependencies", "acceptance_criteria", "evidence", "assumptions"):
            record[key] = list(record[key])
        return record

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "WorkNode":
        return cls(
            node_id=str(record["node_id"]),
            kind=str(record["kind"]),
            title=str(record["title"]),
            status=str(record.get("status") or "PENDING"),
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
        )


@dataclass
class TaskWorkGraph:
    task_id: str
    revision: int = 0
    nodes: dict[str, WorkNode] = field(default_factory=dict)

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
        if node.status == "VERIFIED":
            return node
        updated = WorkNode(
            **{
                **node.to_record(),
                "status": "IN_PROGRESS",
                "evidence": tuple(dict.fromkeys((*node.evidence, *evidence))),
                "activated": True,
            }
        )
        self.nodes[node_id] = updated
        self.revision += 1
        return updated

    def update(
        self,
        node_id: str,
        *,
        status: str,
        evidence: tuple[str, ...] = (),
        diagnosis: str | None = None,
        checkpoint_id: str | None = None,
    ) -> WorkNode:
        node = self.nodes.get(node_id)
        if node is None:
            raise WorkGraphError(f"unknown work node {node_id!r}")
        if status == "VERIFIED" and any(
            self.nodes[dependency].status != "VERIFIED"
            for dependency in node.dependencies
        ):
            raise WorkGraphError(f"work node {node_id!r} has unverified dependencies")
        if status == "VERIFIED" and not node.activated:
            raise WorkGraphError(f"work node {node_id!r} was not activated by the kernel")
        if status in {"FAILED", "BLOCKED"} and not diagnosis:
            raise WorkGraphError(f"work node {node_id!r} requires a changed diagnosis")
        if status == "IN_PROGRESS" and node.status in {"FAILED", "BLOCKED"}:
            normalized = " ".join(str(diagnosis or "").casefold().split())
            previous = " ".join(str(node.diagnosis or "").casefold().split())
            if not normalized or normalized == previous:
                raise WorkGraphError(
                    f"work node {node_id!r} requires a materially changed diagnosis"
                )
        updated = WorkNode(
            **{
                **node.to_record(),
                "status": status,
                "evidence": tuple(dict.fromkeys((*node.evidence, *evidence))),
                "diagnosis": diagnosis if diagnosis is not None else node.diagnosis,
                "checkpoint_id": checkpoint_id or node.checkpoint_id,
                "failure_fingerprint": _failure_fingerprint(diagnosis)
                if status in {"FAILED", "BLOCKED"}
                else None,
            }
        )
        self.nodes[node_id] = updated
        self.revision += 1
        return updated

    def ready_nodes(self) -> tuple[WorkNode, ...]:
        return tuple(
            node
            for node in self.nodes.values()
            if node.kind != "objective"
            if node.status == "PENDING"
            and all(self.nodes[dependency].status == "VERIFIED" for dependency in node.dependencies)
        )

    def invalidation_set(self, invalidated: tuple[str, ...]) -> tuple[str, ...]:
        invalidated_ids = set(invalidated)
        changed = True
        while changed:
            changed = False
            for node in self.nodes.values():
                if (
                    node.status == "VERIFIED"
                    and set(node.dependencies) & invalidated_ids
                    and node.node_id not in invalidated_ids
                ):
                    invalidated_ids.add(node.node_id)
                    changed = True
        return tuple(sorted(invalidated_ids - set(invalidated)))

    def to_record(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "task_id": self.task_id,
            "revision": self.revision,
            "nodes": [self.nodes[key].to_record() for key in sorted(self.nodes)],
        }

    def digest(self) -> str:
        return hashlib.sha256(
            json.dumps(self.to_record(), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

    @classmethod
    def from_record(cls, record: dict[str, Any]) -> "TaskWorkGraph":
        graph = cls(task_id=str(record["task_id"]), revision=int(record.get("revision") or 0))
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
