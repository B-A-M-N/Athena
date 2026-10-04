"""Comparison lifecycle mechanism subordinate to FusionOrchestrator.

Owns how verified alternatives are classified and retained; the orchestrator
remains the single entrypoint and never delegates authority to this helper.
"""

from __future__ import annotations

import asyncio
import time
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from athena.fusion.orchestrator import FusionOrchestrator

from athena.fusion.comparison_evidence import classify_certificates, collect_candidate_records
from athena.fusion.experiment_planning import plan_experiments
from athena.fusion.candidate_selection import select_verified_candidate

__all__ = ["ComparisonLifecycle"]


class ComparisonLifecycle:
    """Classify candidates and persist exact selection evidence."""

    def __init__(self, orchestrator: "FusionOrchestrator") -> None:
        self._orchestrator = orchestrator

    @staticmethod
    def plan_experiments(experiments: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Reject duplicate hypotheses and rank diagnostic value before execution."""
        return plan_experiments(experiments)

    async def compare(
        self,
        *,
        task_id: str,
        proposals: list[list[dict]],
        invariants: list[dict] | None,
        profile: str | None,
        parallel: bool = False,
        max_parallel: int = 2,
        experiment_plan: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        orch = self._orchestrator
        if len(proposals) < 2:
            raise ValueError("compare requires at least two proposals")
        if len(proposals) > 8:
            raise ValueError("compare accepts at most eight proposals")

        def _run(index: int, proposal: list[dict]):
            if not proposal:
                return {
                    "candidate_index": index,
                    "status": "FAILED",
                    "verified": False,
                    "error": "proposal must be non-empty",
                }
            return orch.run_experiment(
                task_id=task_id,
                proposal=proposal,
                invariants=invariants,
                profile=profile,
                auto_fork_on_failure=False,
            )

        if parallel and len(proposals) > 1:
            semaphore = asyncio.Semaphore(max(1, min(int(max_parallel), 4)))

            async def _bounded(index: int, proposal: list[dict]):
                async with semaphore:
                    return await _run(index, proposal)

            started = time.monotonic()
            baseline = await _bounded(0, proposals[0])
            baseline_ms: float | None = round((time.monotonic() - started) * 1000, 3)
            outcomes = [
                baseline,
                *(
                    await asyncio.gather(
                        *(
                            _bounded(index, proposal)
                            for index, proposal in enumerate(proposals[1:], 1)
                        )
                    )
                ),
            ]
            elapsed_ms = round((time.monotonic() - started) * 1000, 3)
        else:
            outcomes = [await _run(index, proposal) for index, proposal in enumerate(proposals)]
            elapsed_ms = None
            baseline_ms = (
                float(outcomes[0].elapsed_ms)
                if outcomes and not isinstance(outcomes[0], dict)
                else None
            )

        candidates, comparative_evidence = collect_candidate_records(
            proposals, outcomes, experiment_plan
        )

        attempted, verified, _failed, certificates = classify_certificates(orch, candidates)
        comparison = orch.selection_store.create(
            task_id=task_id,
            candidate_branch_ids=attempted,
            verified_branch_ids=verified,
            verification_certificates=certificates,
            comparative_evidence=comparative_evidence,
            selection_recommendation="trusted_acceptance_then_unmet_requirements",
        )
        return {
            "status": "COMPLETED",
            "task_id": task_id,
            "candidate_count": len(candidates),
            "verified_count": len(verified),
            "candidates": candidates,
            "comparison_id": comparison.comparison_id,
            "selection": "kernel_decision_required",
            "reality_mutated": False,
            "parallel": bool(parallel),
            "elapsed_ms": elapsed_ms,
            "sequential_baseline_ms": baseline_ms,
            "experiment_plan": [dict(item) for item in (experiment_plan or ())],
            "selection_recommendation": "trusted_acceptance_then_unmet_requirements",
        }

    async def select_candidate(self, comparison_id: str, branch_id: str) -> dict:
        return await select_verified_candidate(self._orchestrator, comparison_id, branch_id)
