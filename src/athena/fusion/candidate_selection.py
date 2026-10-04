"""Integrity-gated selection of a verified Fusion candidate.

Split out of :class:`~athena.fusion.comparison.ComparisonLifecycle` at a real
ownership boundary: the lifecycle owns *running* alternatives; this module
owns the moment a stored selection is acted on.

Every check here is a refusal, and the refusals are the contract. The selected
branch must still exist, still belong to the comparison's task, still be
VERIFIED, and still carry the candidate fingerprint that was certified at
comparison time. A branch that was verified and has since drifted is not
selected -- it is reported as an integrity error, because a stale certificate
is not evidence of the current tree.

Losing branches are discarded only after the winner passes every check, so a
failed integrity check never destroys the alternatives it was comparing.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from athena.fusion.orchestrator import FusionOrchestrator

__all__ = ["select_verified_candidate"]


async def select_verified_candidate(
    orch: "FusionOrchestrator", comparison_id: str, branch_id: str
) -> dict[str, Any]:

    record = orch.selection_store.select(comparison_id, branch_id)

    branch = orch.shadow.get_branch(branch_id)

    if branch is None or branch.task_id != record.task_id:
        raise RuntimeError(f"selection_integrity_error: selected branch {branch_id} is unavailable")

    if branch.status != "VERIFIED":
        raise RuntimeError(
            f"selection_integrity_error: selected branch {branch_id} is "
            f"{branch.status}, not VERIFIED"
        )

    expected_fingerprint = record.selected_branch_fingerprint

    if expected_fingerprint:
        live_certificate = branch.verification_certificate

        to_record = getattr(live_certificate, "to_record", None)

        live_record = to_record() if callable(to_record) else dict(live_certificate or {})

        if live_record.get("candidate_fingerprint") != expected_fingerprint:
            raise RuntimeError(
                "selection_integrity_error: selected branch fingerprint no longer "
                "matches the comparison certificate"
            )

    discarded: list[dict] = []

    for rejected_id in record.rejected_branch_ids:
        rejected = orch.shadow.get_branch(rejected_id)

        if rejected is not None and rejected.status == "VERIFIED":
            outcome = await orch.shadow.discard(rejected, reason=f"lost comparison {comparison_id}")

            discarded.append({"branch_id": rejected_id, "status": outcome.get("status")})

    return {
        "comparison_id": comparison_id,
        "selected_branch_id": record.selected_branch_id,
        "rejected_branch_ids": record.rejected_branch_ids,
        "discarded": discarded,
        "lifecycle": record.lifecycle,
    }
