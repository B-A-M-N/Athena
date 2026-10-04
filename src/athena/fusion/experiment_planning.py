"""Experiment planning and diagnostic ranking for Fusion comparisons.

Split out of :class:`~athena.fusion.comparison.ComparisonLifecycle` at a real
ownership boundary: the lifecycle owns *running* alternatives and recording
the selection; this module owns deciding which alternatives are worth running
and in what order.

The rejections are the point. An experiment set with a duplicated proposal or
a duplicated hypothesis is not a comparison -- it spends verification budget
re-measuring the same thing -- so those are refused rather than deduplicated.
Ranking then puts the cheapest, most-requirement-covering experiments first,
with the proposal digest as a deterministic tiebreak so two equivalent plans
always execute in the same order.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

__all__ = ["plan_experiments"]


def plan_experiments(experiments: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Reject duplicate hypotheses and rank diagnostic value before execution."""

    planned: list[dict[str, Any]] = []

    proposal_ids: set[str] = set()

    differentiators: set[str] = set()

    for index, raw in enumerate(experiments):
        proposal = [dict(step) for step in raw.get("proposal") or ()]

        differentiator = str(raw.get("differentiator") or "").strip()

        diagnostic = str(raw.get("expected_diagnostic_value") or "").strip()

        proposal_digest = hashlib.sha256(
            json.dumps(proposal, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()

        differentiator_digest = hashlib.sha256(differentiator.casefold().encode()).hexdigest()

        if not proposal or not differentiator or not diagnostic:
            raise ValueError(
                f"experiment {index} requires proposal, differentiator, and diagnostic value"
            )

        if proposal_digest in proposal_ids:
            raise ValueError(f"experiment {index} duplicates another proposal")

        if differentiator_digest in differentiators:
            raise ValueError(f"experiment {index} duplicates another hypothesis")

        proposal_ids.add(proposal_digest)

        differentiators.add(differentiator_digest)

        planned.append(
            {
                **raw,
                "proposal": proposal,
                "target_requirements": [str(item) for item in raw.get("target_requirements") or ()],
                "estimated_verification_cost": float(raw.get("estimated_verification_cost") or 1.0),
                "proposal_digest": proposal_digest,
            }
        )

    planned.sort(
        key=lambda item: (
            -len(item["target_requirements"]),
            -1.0 / max(item["estimated_verification_cost"], 0.001),
            item["proposal_digest"],
        )
    )

    return planned
