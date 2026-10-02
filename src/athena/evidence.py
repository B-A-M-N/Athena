"""Neutral work-evidence contracts shared by context and kernel mechanisms."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from athena.protocol.evidence import DispatchReceipt
from athena.strategy import EXTERNAL_ACTION, EXECUTION, MUTATION, OBSERVATION

__all__ = ["WorkEvidence", "result_qualifies_as_work_evidence"]


@dataclass(frozen=True)
class WorkEvidence:
    """Typed proof that a capability crossed the requested work boundary."""

    kind: str
    capability_id: str
    operation: str = ""
    call_id: str = ""
    mutation_ref: str | None = None
    # Neutral causal receipt for executed work that was not itself a
    # workspace mutation (for example, an executed process or command).
    causal_ref: str | None = None
    artifact_ref: str | None = None
    external_receipt: str | None = None
    research_ready: bool = False
    research_bundle_id: str | None = None
    research_requirement_ids: tuple[str, ...] = ()
    research_evidence_ids: tuple[str, ...] = ()
    research_gap_ids: tuple[str, ...] = ()
    # Canonical resource identities actually touched by the call.
    resources: tuple[str, ...] = ()


_CONTROL_CAPABILITIES = frozenset(
    {
        "capabilities",
        "skills",
        "workflows",
        "reflection",
        "request_input",
        "delegate.status",
        "delegate.collect",
        "schedule.describe",
        "schedule.list",
        "workflow.describe",
        "workflow.list",
    }
)
_READ_OPERATIONS = frozenset(
    {"read", "list", "stat", "get", "exists", "open", "diff", "status", "inspect"}
)
_MUTATION_OPERATIONS = frozenset(
    {
        "write",
        "patch",
        "mkdir",
        "copy",
        "move",
        "delete",
        "remove",
        "update",
        "create",
        "apply",
        "save",
    }
)


@dataclass(frozen=True)
class _ResearchProof:
    ready: bool = False
    bundle_id: str | None = None
    requirement_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    gap_ids: tuple[str, ...] = ()


def _research_evidence_from_metadata(metadata: dict[str, Any]) -> _ResearchProof:
    """Extract capability-owned research completion proof without losing it."""
    research_completion = metadata.get("research_completion")
    if not isinstance(research_completion, dict):
        return _ResearchProof()
    return _ResearchProof(
        ready=research_completion.get("ready") is True,
        bundle_id=str(research_completion.get("bundle_id"))
        if research_completion.get("bundle_id")
        else None,
        requirement_ids=tuple(
            str(item) for item in research_completion.get("requirement_ids") or ()
        ),
        evidence_ids=tuple(str(item) for item in research_completion.get("evidence_ids") or ()),
        gap_ids=tuple(str(item) for item in research_completion.get("closed_gap_ids") or ()),
    )


def result_qualifies_as_work_evidence(
    result: Any,
    *,
    call: Any = None,
    required_kind: str | None = None,
) -> WorkEvidence | None:
    """Convert one successful result into qualifying, typed work evidence.

    Discovery/control results are intentionally not ordinary work evidence:
    finding a capability, recalling memory, listing a workflow, or asking a
    delegate for status cannot satisfy a task that required the underlying
    observation, execution, mutation, artifact, or external receipt.
    """
    if not bool(getattr(result, "ok", False)):
        status = getattr(getattr(result, "status", None), "value", None)
        if status != "ok":
            return None
    capability_id = str(getattr(result, "capability_id", "") or "")
    base_capability = capability_id.split(".", 1)[0]
    # Canonical dispatch receipt: authoritative proof path first.
    receipt = DispatchReceipt.from_result_metadata(
        call_id=str(getattr(result, "call_id", "") or ""),
        capability_id=capability_id,
        metadata=dict(getattr(result, "metadata", None) or {}),
    )
    # Parse capability-owned research proof once so both canonical receipt
    # and legacy paths retain research completion evidence.
    metadata = dict(getattr(result, "metadata", None) or {})
    research = _research_evidence_from_metadata(metadata)
    if receipt is not None and receipt.qualifies_as_work_evidence():
        resolved = {effect.casefold() for effect in receipt.resolved_effects}
        if resolved & {"write_local", "delete"} or receipt.mutation_ref:
            kind = MUTATION
        elif (
            resolved & {"network_write", "external_message", "external_publish"}
            or receipt.external_receipt
        ):
            kind = EXTERNAL_ACTION
        elif resolved & {"execute", "spawn_process"}:
            kind = EXECUTION
        elif receipt.resolved_resource_ids:
            kind = OBSERVATION
        else:
            kind = "artifact" if str(getattr(result, "ref_uri", "") or "") else OBSERVATION
        operation = str(
            (getattr(call, "arguments", None) or {}).get("operation")
            or metadata.get("operation")
            or ""
        ).casefold()
        evidence = WorkEvidence(
            kind=kind,
            capability_id=capability_id,
            operation=operation,
            call_id=receipt.call_id,
            mutation_ref=receipt.mutation_ref,
            causal_ref=receipt.causal_ref,
            artifact_ref=str(getattr(result, "ref_uri", "") or "") or None,
            external_receipt=receipt.external_receipt,
            research_ready=research.ready,
            research_bundle_id=research.bundle_id,
            research_requirement_ids=research.requirement_ids,
            research_evidence_ids=research.evidence_ids,
            research_gap_ids=research.gap_ids,
            resources=receipt.resolved_resource_ids,
        )
        if required_kind is not None and required_kind not in {
            kind,
            "artifact" if evidence.artifact_ref else kind,
        }:
            return None
        return evidence
    if not capability_id or capability_id in _CONTROL_CAPABILITIES:
        return None
    arguments = dict(getattr(call, "arguments", None) or {})
    operation = str(
        arguments.get("operation") or arguments.get("action") or metadata.get("operation") or ""
    ).casefold()
    if capability_id.startswith("capabilities."):
        return None
    if capability_id.startswith("skills."):
        return None
    if capability_id.startswith("workflows."):
        return None
    if base_capability == "memory" and operation in {
        "",
        "recall",
        "search",
        "list",
        "get",
        "inspect",
    }:
        return None
    if base_capability == "workflow" and operation in {
        "",
        "list",
        "describe",
        "inspect",
    }:
        return None
    if base_capability == "delegate" and operation == "status":
        return None
    mutation = metadata.get("mutation")
    mutation_ref = None
    if isinstance(mutation, dict):
        mutation_ref = str(mutation.get("mutation_id") or mutation.get("id") or "") or None
    mutation_ref = (
        mutation_ref
        or str(metadata.get("mutation_ref") or metadata.get("mutation_id") or "")
        or None
    )
    artifact_ref = (
        str(getattr(result, "ref_uri", None) or metadata.get("artifact_uri") or "") or None
    )
    receipt = metadata.get("external_receipt") or metadata.get("receipt_id")
    external_receipt = str(receipt) if receipt else None
    # Loose resolved-resource metadata is no longer trusted on the legacy
    # path; only the dispatcher receipt can carry resource proof.
    capability_leaf = capability_id.rsplit(".", 1)[-1]
    # This is the legacy compatibility path.  Once current dispatch always
    # emits the nested receipt, capability/operation-name inference remains
    # only for adapters that predate the receipt schema.
    if (
        capability_id in {"execute", "shell", "process"}
        or capability_leaf in {"execute", "shell", "process"}
        or operation in {"run", "exec", "execute", "pytest"}
    ):
        kind = EXECUTION
    elif operation in _MUTATION_OPERATIONS or mutation_ref is not None:
        kind = MUTATION
    elif external_receipt is not None:
        kind = EXTERNAL_ACTION
    elif artifact_ref is not None and required_kind in {None, "artifact"}:
        kind = "artifact"
    elif operation in _READ_OPERATIONS or capability_id in {"fs", "git", "research", "http"}:
        kind = OBSERVATION
    else:
        kind = OBSERVATION

    evidence = WorkEvidence(
        kind=kind,
        capability_id=capability_id,
        operation=operation,
        call_id=str(getattr(result, "call_id", "") or ""),
        mutation_ref=mutation_ref,
        causal_ref=receipt.causal_ref if receipt is not None else None,
        artifact_ref=artifact_ref,
        external_receipt=external_receipt,
        research_ready=research.ready,
        research_bundle_id=research.bundle_id,
        research_requirement_ids=research.requirement_ids,
        research_evidence_ids=research.evidence_ids,
        research_gap_ids=research.gap_ids,
        resources=(),
    )
    if required_kind is not None and required_kind not in {
        kind,
        "artifact" if artifact_ref else kind,
    }:
        return None
    return evidence
