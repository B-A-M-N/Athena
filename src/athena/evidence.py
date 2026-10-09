"""Neutral work-evidence contracts shared by context and kernel mechanisms."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from athena.protocol.evidence import DispatchReceipt
from athena.strategy import EXTERNAL_ACTION, EXECUTION, MUTATION, OBSERVATION

from athena.evidence_records import WorkEvidence
from athena.evidence_legacy import legacy_qualifies_as_work_evidence

__all__ = ["WorkEvidence", "result_qualifies_as_work_evidence"]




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
    # Parse capability-owned research proof once so both canonical receipt
    # and legacy paths retain research completion evidence.
    metadata = dict(getattr(result, "metadata", None) or {})
    research = _research_evidence_from_metadata(metadata)
    # Canonical dispatch receipt: authoritative proof path. An explicitly
    # present receipt has only two outcomes -- valid canonical evidence or
    # rejected evidence. It must never downgrade to weaker legacy inference.
    receipt_present = "dispatch_receipt" in metadata
    receipt = DispatchReceipt.from_result_metadata(
        call_id=str(getattr(result, "call_id", "") or ""),
        capability_id=capability_id,
        metadata=metadata,
    )
    if receipt_present:
        if receipt is None or not receipt.qualifies_as_work_evidence():
            return None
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
    return legacy_qualifies_as_work_evidence(
        result,
        capability_id=capability_id,
        metadata=metadata,
        research=research,
        required_kind=required_kind,
        call=call,
    )
