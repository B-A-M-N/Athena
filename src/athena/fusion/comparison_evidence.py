"""Comparative-evidence collection for verified Fusion alternatives.

Split out of :class:`~athena.fusion.comparison.ComparisonLifecycle` at a real
ownership boundary: the lifecycle owns *when* alternatives are compared and
which selection is finally recorded; this module owns turning raw experiment
outcomes into the normalized evidence and certificate projections the
selection store persists.

Two invariants are load-bearing here:

* a branch only counts as verified when its shadow branch still carries a
  verification certificate. `verified` on an outcome is a claim; the
  certificate is the evidence, and a candidate without one is moved to
  ``failed`` rather than trusted;
* comparative evidence is keyed by branch id so the same evidence can be
  cross-referenced from both the candidate record and the comparison record
  without re-deriving it.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from athena.fusion.orchestrator import FusionOrchestrator

__all__ = ["collect_candidate_records", "classify_certificates"]


def collect_candidate_records(
    proposals: list[list[dict]],
    outcomes: list[Any],
    experiment_plan: list[dict[str, Any]] | None,
) -> tuple[list[dict[str, Any]], dict[str, dict]]:
    """Normalize raw outcomes into candidate records plus comparative evidence."""
    candidates: list[dict[str, Any]] = []
    comparative_evidence: dict[str, dict] = {}
    for index, _proposal in enumerate(proposals):
        outcome = outcomes[index]
        if isinstance(outcome, dict):
            candidates.append(outcome)
            continue
        record = {"candidate_index": index, **dataclasses.asdict(outcome)}
        branch_id = str(outcome.branch_id or "")
        evidence = {
            "verified": bool(outcome.verified),
            "elapsed_ms": outcome.elapsed_ms,
            "changed_resource_count": len(outcome.changed_resources),
            "changed_resources": list(outcome.changed_resources),
            "verification_checks": len(outcome.verification),
            "verification_passed": sum(
                1 for item in outcome.verification if item.get("passed") is True
            ),
            "failure_record": dict(outcome.failure_record),
            "experiment_plan": (
                dict(experiment_plan[index])
                if experiment_plan and index < len(experiment_plan)
                else None
            ),
        }
        record["comparative_evidence"] = evidence
        if branch_id:
            comparative_evidence[branch_id] = evidence
        candidates.append(record)
    return candidates, comparative_evidence


def classify_certificates(
    orchestrator: "FusionOrchestrator",
    candidates: list[dict[str, Any]],
) -> tuple[list[str], list[str], list[str], dict[str, dict]]:
    """Split candidates into verified and failed by certificate presence.

    Returns ``(attempted, verified, failed, certificates)``.
    """
    attempted: list[str] = []
    verified: list[str] = []
    failed: list[str] = []
    certificates: dict[str, dict] = {}
    for record in candidates:
        branch_id = str(record.get("branch_id") or "")
        if not branch_id:
            continue
        attempted.append(str(branch_id))
        if not record.get("verified"):
            failed.append(str(branch_id))
            continue
        branch = orchestrator.shadow.get_branch(str(branch_id))
        certificate = getattr(branch, "verification_certificate", None)
        to_record = getattr(certificate, "to_record", None)
        certificate_record = to_record() if callable(to_record) else dict(certificate or {})
        if not certificate_record:
            failed.append(str(branch_id))
            continue
        verified.append(str(branch_id))
        certificates[str(branch_id)] = {
            "branch_id": branch_id,
            "certificate_hash": certificate_record.get("certificate_hash"),
            "certificate_id": certificate_record.get("certificate_id"),
            "candidate_fingerprint": certificate_record.get("candidate_fingerprint"),
            "proof_plan_id": certificate_record.get("proof_plan_id"),
            "record": certificate_record,
        }
    return attempted, verified, failed, certificates
