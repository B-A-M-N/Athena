"""Deterministic research planning.

Split out of :class:`~athena.research.service.ResearchService` at a real
ownership boundary: the service owns the capability surface; this module owns
what a research *plan* means.

Planning is deliberately deterministic.  It creates durable gaps for explicit
requirements and searches **only already captured snapshots** -- acquisition
remains the separate policy-controlled ``fetch`` route.  That separation is
what stops planning from silently reaching the network, and it is why this
module takes no discovery or network port.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

from athena.protocol.capabilities import CapabilityResult
from athena.research.models import ResearchGap
from athena.research.result_codec import (
    json_text as _json,
    result as _result,
    strings as _strings,
    unique_candidates as _unique_candidates,
)

__all__ = ["plan_research"]


async def plan_research(
    request: Any,
    args: Mapping[str, Any],
    context: Any,
    *,
    store: Any,
    search_content: Any,
) -> CapabilityResult:
    """Persist a bounded research plan and retrieve local candidates.

    Planning is intentionally deterministic.  It creates durable gaps for
    explicit requirements and searches only already captured snapshots;
    acquisition remains the separate policy-controlled ``fetch`` route.
    """
    if not request.task_id:
        return _result(request, ok=False, error="plan requires a task")
    objective = str(args.get("objective") or "").strip()
    raw_requirements = args.get("requirements")
    if not objective:
        return _result(request, ok=False, error="plan requires objective")
    if not isinstance(raw_requirements, list) or not raw_requirements:
        return _result(request, ok=False, error="plan requires requirements")
    global_queries = _strings(args.get("queries"), limit=10)
    plan_input = {
        "task_id": request.task_id,
        "objective": objective,
        "requirements": raw_requirements,
        "queries": global_queries,
    }
    plan_id = (
        "plan_"
        + hashlib.sha256(
            json.dumps(plan_input, sort_keys=True, separators=(",", ":"), default=str).encode()
        ).hexdigest()[:24]
    )
    planned: list[dict[str, Any]] = []
    for index, raw in enumerate(raw_requirements):
        if not isinstance(raw, Mapping):
            return _result(request, ok=False, error="plan requirements must be objects")
        question = str(raw.get("question") or "").strip()
        if not question:
            return _result(request, ok=False, error="each plan requirement needs a question")
        requirement_id = str(raw.get("id") or f"requirement-{index + 1}")
        claim_id = str(raw.get("claim_id") or "").strip() or None
        queries = _strings(raw.get("queries"), limit=5) or global_queries or [question]
        metadata = {
            **dict(args.get("metadata") or {}),
            "plan_id": plan_id,
            "requirement_id": requirement_id,
            "claim_id": claim_id,
            "queries": queries,
        }
        gap = ResearchGap.create(
            objective,
            question,
            kind=str(raw.get("kind") or args.get("kind") or "unsupported_claim"),
            required=bool(raw.get("required", True)),
            task_id=request.task_id,
            metadata=metadata,
        )
        await store.save_gap(gap)
        candidates: list[dict[str, Any]] = []
        for query in queries:
            candidates.extend(
                await search_content(
                    query,
                    task_id=request.task_id,
                    project_id=getattr(getattr(context, "workspace", None), "id", None),
                    limit=5,
                )
            )
        planned.append(
            {
                "id": requirement_id,
                "claim_id": claim_id,
                "question": question,
                "gap": gap.to_record(),
                "queries": queries,
                "candidate_count": len(candidates),
                "candidates": _unique_candidates(candidates),
            }
        )
    return _result(
        request,
        output=_json(
            {
                "plan_id": plan_id,
                "objective": objective,
                "requirements": planned,
            }
        ),
    )
