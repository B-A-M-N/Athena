"""Legacy capability-name inference for work-evidence qualification.

Split out of :mod:`athena.evidence` at a real ownership boundary, and the
split is the point of the module.

:func:`~athena.evidence.result_qualifies_as_work_evidence` first tries the
canonical path: the dispatcher receipt, which carries what Athena actually
resolved, executed, and caused. That path is authoritative and is preferred
whenever it exists.

This module is the fallback for adapters that predate the receipt schema. It
infers an evidence kind from capability and operation *names* alone, which is
strictly weaker -- hence two rules that make it safe to keep at all:

* control capabilities never produce work evidence. Finding a capability,
  recalling a memory, listing a workflow, or asking a delegate for status
  cannot satisfy a task that required the underlying observation, execution,
  mutation, artifact, or external receipt;
* loose resolved-resource metadata and loose mutation/external identifiers
  are never trusted as modern proof. This path may classify capability
  execution by name for genuinely receipt-less adapters, but it always
  reports ``resources=()`` and leaves proof identifiers unset.

Anything that needs real proof must arrive with a receipt; this path exists so
an older adapter is not silently credited with work it never proved.
"""

from __future__ import annotations

from typing import Any

from athena.evidence_records import WorkEvidence
from athena.strategy import EXTERNAL_ACTION, EXECUTION, MUTATION, OBSERVATION

__all__ = ["legacy_qualifies_as_work_evidence"]


class ResearchProof:
    ready: bool = False
    bundle_id: str | None = None
    requirement_ids: tuple[str, ...] = ()
    evidence_ids: tuple[str, ...] = ()
    gap_ids: tuple[str, ...] = ()


def research_evidence_from_metadata(metadata: dict[str, Any]) -> ResearchProof:
    """Extract capability-owned research completion proof without losing it."""
    research_completion = metadata.get("research_completion")
    if not isinstance(research_completion, dict):
        return ResearchProof()
    return ResearchProof(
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


CONTROL_CAPABILITIES = frozenset(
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


READ_OPERATIONS = frozenset(
    {"read", "list", "stat", "get", "exists", "open", "diff", "status", "inspect"}
)


MUTATION_OPERATIONS = frozenset(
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


def legacy_qualifies_as_work_evidence(
    result: Any,
    *,
    capability_id: str,
    metadata: dict[str, Any],
    research: Any,
    required_kind: str | None,
    call: Any = None,
) -> WorkEvidence | None:
    """Infer work evidence from names, for adapters that predate the receipt schema."""
    base_capability = capability_id.split(".", 1)[0]
    if not capability_id or capability_id in CONTROL_CAPABILITIES:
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
    # F5/P0-04: loose mutation and external identifiers are compatibility
    # markers, not proof.  They are deliberately not promoted into the typed
    # evidence fields; only the dispatcher receipt can carry causal, mutation,
    # or external proof identities.
    mutation_ref = None
    artifact_ref = (
        str(getattr(result, "ref_uri", None) or metadata.get("artifact_uri") or "") or None
    )
    external_receipt = None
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
    elif operation in MUTATION_OPERATIONS or mutation_ref is not None:
        kind = MUTATION
    elif external_receipt is not None:
        kind = EXTERNAL_ACTION
    elif artifact_ref is not None and required_kind in {None, "artifact"}:
        kind = "artifact"
    elif operation in READ_OPERATIONS or capability_id in {"fs", "git", "research", "http"}:
        kind = OBSERVATION
    else:
        kind = OBSERVATION

    evidence = WorkEvidence(
        kind=kind,
        capability_id=capability_id,
        operation=operation,
        call_id=str(getattr(result, "call_id", "") or ""),
        mutation_ref=mutation_ref,
        # F5: loose receipt metadata is a string, not a DispatchReceipt.
        # The legacy path has no causal-ref authority; only the canonical
        # dispatcher receipt can carry causal proof.
        causal_ref=None,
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
