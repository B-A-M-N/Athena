"""Durable proof persistence for generated capability candidates."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from athena.affordances.models import AffordanceScope, GeneratedCapability

if TYPE_CHECKING:
    from athena.affordances.fabric import CapabilityFabric

__all__ = ["persist_generated_candidate", "update_generated_proof"]


async def update_generated_proof(
    fabric: CapabilityFabric,
        capability_id: str,
        proof_record: dict[str, Any],
    ) -> None:
        """Persist execution proof for a durable generated capability.

        Task-local proof is kept in memory until the capability becomes a
        durable candidate. Once that candidate exists, event-derived proof
        updates must reach its store record too, or promotion after a later
        restart would lose the verification evidence.
        """
        record = fabric._records.get(capability_id)
        if record is None or record.scope not in {
            AffordanceScope.TASK,
            AffordanceScope.CANDIDATE,
            AffordanceScope.PROJECT,
            AffordanceScope.USER,
        }:
            return
        updated = replace(record, proof_record=dict(proof_record))
        usage = dict(proof_record.get("usage") or {})
        updated = replace(
            updated,
            lifecycle_state=str(proof_record.get("lifecycle_state") or updated.lifecycle_state),
            quality_score=float(proof_record.get("quality_score") or updated.quality_score),
            use_count=int(usage.get("uses", updated.use_count)),
            success_count=int(usage.get("successes", updated.success_count)),
            failure_count=int(usage.get("failures", updated.failure_count)),
            last_used_at=proof_record.get("last_used_at") or updated.last_used_at,
            lifecycle_history=tuple(
                list(updated.lifecycle_history)
                + [
                    {
                        "event": "proof_updated",
                        "usage": usage,
                        "quality_score": proof_record.get("quality_score"),
                    }
                ]
            )[-100:],
        )
        fabric._records[capability_id] = updated
        # Proof quality and usage affect discovery/strategy scores, so they
        # are part of the same revision boundary as overlay registration.
        fabric._invalidate_availability()
        owner = (
            updated.project_scope
            if updated.scope is AffordanceScope.PROJECT
            else updated.user_scope
            if updated.scope is AffordanceScope.USER
            else updated.task_scope
        ) or str(updated.provenance.get("owner") or "")
        if fabric._store is None or not owner:
            return
        if updated.scope is AffordanceScope.TASK:
            # Ordinary task-local calls are not durable. Only continue when
            # the lifecycle has already retained a candidate with this id.
            candidate = await fabric._store.get(capability_id, task_id=owner)
            if candidate is None:
                return
        await fabric._store.update_proof(capability_id, dict(proof_record))
        fabric._history.setdefault(capability_id, []).append(
            {
                "event": "proof_updated",
                "scope": updated.scope.value,
                "owner": owner,
                "usage": dict(proof_record.get("usage") or {}),
            }
        )


async def persist_generated_candidate(
    fabric: CapabilityFabric,
        generated: GeneratedCapability,
    ) -> None:
        """Retain a proven task capability as a reviewable candidate.

        Candidates are durable records, not active overlays.  They therefore
        do not enter the task/project/user executor maps and cannot become
        callable merely because a task used them repeatedly.  Promotion still
        requires the explicit synthesis operation and a fresh target-scope
        validation pass.
        """
        if fabric._store is None or generated.scope is not AffordanceScope.CANDIDATE:
            return
        owner = generated.task_scope or str(generated.provenance.get("task_id") or "")
        if not owner:
            raise RuntimeError(f"candidate {generated.id} has no owning task")
        history = list(generated.lifecycle_history)
        history.append(
            {
                "event": "candidate_created",
                "owner": owner,
                "quality_score": generated.quality_score,
                "use_count": generated.use_count,
            }
        )
        await fabric._store.save(
            replace(generated, lifecycle_history=tuple(history[-100:])),
            owner=owner,
        )
        fabric._history.setdefault(generated.id, []).append(
            {
                "event": "candidate_created",
                "scope": "candidate",
                "owner": owner,
            }
        )
