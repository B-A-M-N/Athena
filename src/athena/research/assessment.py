"""Evidence assessment, critique, and bundling for research work.

Split out of :class:`~athena.research.service.ResearchService` at a real
ownership boundary: the service owns the capability surface; this module owns
what evidence *proves*.

The rules are deliberately fail-closed:

* **only durably verified evidence closes a gap.** An assessment that cannot
  resolve the evidence against its source leaves the gap open rather than
  treating an unverifiable claim as supported;
* **visibility is checked before assessment.** Evidence the requesting task
  may not see is excluded from assessment entirely, so a narrow request can
  never launder a hidden source into a verified conclusion;
* **bundling requires verified evidence.** An unverified item cannot reach a
  bundle, so a bundle is a statement about proof rather than a summary of
  hopes.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.protocol.capabilities import CapabilityResult
from athena.research.models import (
    EvidenceBundle,
    EvidenceObject,
    classify_evidence_quality,
)
from athena.research.result_codec import (
    evidence_visible as _evidence_visible,
    json_text as _json,
    result as _result,
)

__all__ = ["assess_evidence", "bundle_evidence", "critique_evidence"]


async def assess_evidence(
    request: Any,
    args: Mapping[str, Any],
    context: Any,
    *,
    store: Any,
    verify_evidence: Any,
) -> CapabilityResult:
    """Assess captured evidence and close only durably verified gaps."""
    if not request.task_id:
        return _result(request, ok=False, error="assess requires a task")
    gap_ids = {str(value) for value in args.get("gap_ids") or ()}
    requested_evidence = {str(value) for value in args.get("evidence_ids") or ()}
    requested_claims = {str(value) for value in args.get("claim_ids") or ()}
    workspace_id = getattr(getattr(context, "workspace", None), "id", None)
    gaps = await store.list_gaps(task_id=request.task_id, limit=200)
    evidence = await store.list_evidence(
        task_id=request.task_id,
        project_id=workspace_id,
        limit=200,
    )
    visible: list[EvidenceObject] = []
    for item in evidence:
        if await _evidence_visible(item, request, context, store.get_source):
            visible.append(item)
    by_id = {item.id: item for item in visible}
    assessed: list[dict[str, Any]] = []
    for gap in gaps:
        if gap_ids and gap.id not in gap_ids:
            assessed.append(gap.to_record())
            continue
        metadata = dict(gap.metadata)
        requirement_id = str(metadata.get("requirement_id") or "")
        claim_id = str(metadata.get("claim_id") or "")
        candidates = [
            item
            for item in visible
            if (
                (requested_evidence and item.id in requested_evidence)
                or (requested_claims and item.claim_id in requested_claims)
                or (claim_id and item.claim_id == claim_id)
                or (requirement_id and item.metadata.get("requirement_id") == requirement_id)
            )
        ]
        checks: list[dict[str, Any]] = []
        for item in candidates:
            source = await store.get_source(item.source_id)
            checks.append(
                {
                    "evidence_id": item.id,
                    **await verify_evidence(item, source),
                }
            )
        candidate_ids = {item.id for item in candidates}
        conflicts = [
            item.id
            for item in candidates
            if any(
                related_id in candidate_ids
                or (
                    related_id in by_id
                    and by_id[related_id].claim_id is not None
                    and by_id[related_id].claim_id == item.claim_id
                )
                for related_id in item.contradicts
            )
        ]
        verified = [
            check["evidence_id"]
            for check in checks
            if check.get("status") == "verified" and check.get("quality") == "supported"
        ]
        can_close = (
            bool(candidates)
            and bool(verified)
            and not conflicts
            and all(
                check.get("status") == "verified" and check.get("quality") == "supported"
                for check in checks
            )
        )
        updated = gap
        if gap.status == "OPEN" and can_close:
            updated = (
                await store.close_gap(
                    gap.id,
                    evidence_ids=tuple(verified),
                    task_id=request.task_id,
                )
                or gap
            )
        record = updated.to_record()
        record["assessment"] = {
            "candidate_evidence_ids": [item.id for item in candidates],
            "verification": checks,
            "verified_evidence_ids": verified,
            "conflicts": conflicts,
            "closed_now": updated.status == "CLOSED" and gap.status != "CLOSED",
        }
        assessed.append(record)
    required_open = [
        record["id"]
        for record in assessed
        if record.get("required", True) and record.get("status") != "CLOSED"
    ]
    return _result(
        request,
        output=_json(
            {
                "ready": not required_open,
                "required_open_gaps": required_open,
                "gaps": assessed,
            }
        ),
    )


async def critique_evidence(
    request: Any,
    args: Mapping[str, Any],
    context: Any,
    *,
    store: Any,
    verify_evidence: Any,
) -> CapabilityResult:
    """Run bounded, deterministic evidence-quality critique questions."""
    if not request.task_id:
        return _result(request, ok=False, error="critique requires a task")
    workspace_id = getattr(getattr(context, "workspace", None), "id", None)
    evidence = await store.list_evidence(
        task_id=request.task_id,
        project_id=workspace_id,
        claim_id=None,
        limit=200,
    )
    wanted_claims = {str(value) for value in args.get("claim_ids") or ()}
    if wanted_claims:
        evidence = [item for item in evidence if item.claim_id in wanted_claims]
    groups: dict[str, list[str]] = {}
    source_records: dict[str, Any] = {}
    quality_counts: dict[str, int] = {}
    for item in evidence:
        source = await store.get_source(item.source_id)
        if source is None or not await _evidence_visible(item, request, context, store.get_source):
            continue
        quality = classify_evidence_quality(item, source)
        quality_counts[quality] = quality_counts.get(quality, 0) + 1
        source_records[source.id] = source
        metadata = dict(source.metadata)
        group = str(
            metadata.get("independence_group")
            or metadata.get("source_family")
            or metadata.get("canonical_domain")
            or source.canonical_uri
        )
        groups.setdefault(group, []).append(item.id)
    # Report the evidence objects that make a contradiction claim.  The
    # related IDs are useful edges, but returning only those targets would
    # misidentify which source asserted the conflict.
    contradictions = sorted(item.id for item in evidence if item.contradicts)
    min_groups = max(1, min(int(args.get("min_independent_groups") or 2), 10))
    independent_groups = sorted(groups)
    primary_sources = [
        source.id
        for source in source_records.values()
        if str(source.metadata.get("primary_secondary") or "").casefold() == "primary"
        or source.authority_class in {"primary", "official"}
    ]
    return _result(
        request,
        output=_json(
            {
                "evidence_count": len(evidence),
                "independent_evidence_groups": independent_groups,
                "independent_group_count": len(independent_groups),
                "meets_independence_threshold": len(independent_groups) >= min_groups,
                "single_group_warning": len(independent_groups) <= 1 and bool(evidence),
                "contradiction_evidence_ids": contradictions,
                "primary_source_candidates": sorted(primary_sources),
                "quality_counts": quality_counts,
                "quality_questions": [
                    question
                    for quality, question in (
                        (
                            "no_evidence",
                            "Which claims still lack a captured source artifact?",
                        ),
                        (
                            "weak",
                            "Which low-confidence evidence needs calibration or corroboration?",
                        ),
                        (
                            "stale",
                            "Which evidence must be refreshed against the current source revision?",
                        ),
                        (
                            "contradicted",
                            "Which contradicted evidence must be resolved before synthesis?",
                        ),
                    )
                    if quality_counts.get(quality, 0)
                ],
                "questions": [
                    "What evidence would falsify this claim?",
                    "Which contradiction materially changes the answer?",
                    "Can a primary source replace this secondary source?",
                ],
            }
        ),
    )


async def bundle_evidence(
    request: Any,
    args: Mapping[str, Any],
    context: Any,
    *,
    store: Any,
    verify_evidence: Any,
) -> CapabilityResult:
    """Return a bounded, task-scoped research packet for synthesis/judgment."""
    if not request.task_id:
        return _result(request, ok=False, error="bundle requires a task")
    workspace_id = getattr(getattr(context, "workspace", None), "id", None)
    limit = int(args.get("limit") or 50)
    sources = await store.list_sources(
        task_id=request.task_id,
        project_id=workspace_id,
        limit=limit,
    )
    evidence = await store.list_evidence(
        task_id=request.task_id,
        project_id=workspace_id,
        limit=limit,
    )
    gaps = await store.list_gaps(task_id=request.task_id, limit=200)
    required_open = [gap.id for gap in gaps if gap.required and gap.status != "CLOSED"]
    unverified_closed: list[str] = []
    quality_counts: dict[str, int] = {}
    for item in evidence:
        source = await store.get_source(item.source_id)
        quality = classify_evidence_quality(item, source)
        quality_counts[quality] = quality_counts.get(quality, 0) + 1
    for gap in gaps:
        if gap.status != "CLOSED" or not gap.required:
            continue
        if not gap.evidence_ids:
            unverified_closed.append(gap.id)
            continue
        for evidence_id in gap.evidence_ids:
            item = await store.get_evidence(evidence_id)
            source = await store.get_source(item.source_id) if item else None
            verification = (
                await verify_evidence(item, source)
                if item is not None
                else {"status": "unverified", "quality": "no_evidence"}
            )
            if (
                verification.get("status") != "verified"
                or verification.get("quality") != "supported"
            ):
                unverified_closed.append(gap.id)
                break
    source_records = [source.to_record() for source in sources]
    evidence_records = [item.to_record() for item in evidence]
    gap_records = [gap.to_record() for gap in gaps]
    groups = sorted(
        {
            str(
                source.metadata.get("independence_group")
                or source.metadata.get("source_family")
                or source.canonical_uri
            )
            for source in sources
        }
    )
    contradictions = sorted({related for item in evidence for related in item.contradicts})
    bundle = EvidenceBundle.create(
        request.task_id,
        ready=not required_open and not unverified_closed,
        sources=source_records,
        evidence=evidence_records,
        gaps=gap_records,
        required_open_gaps=required_open,
        unverified_closed_gaps=unverified_closed,
        independence_groups=groups,
        contradiction_evidence_ids=contradictions,
        evidence_quality_counts=quality_counts,
    )
    return _result(request, output=_json(bundle.to_record()))
