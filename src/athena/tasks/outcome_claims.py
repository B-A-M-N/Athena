"""Typed current-outcome validity claims for completed tasks.

A ``TaskResult`` is immutable history: it proves what happened at completion
time. This module owns the separate current-validity projection: a durable
world-state claim that dependency invalidation can flip to STALE without
mutating the historical result.
"""

from __future__ import annotations

import logging
from typing import Any

from athena.protocol.tasks import TaskResult, TaskStatus
from athena.worldstate.dependencies import DependencyRef

__all__ = ["make_outcome_claim_observer", "record_task_outcome_claim"]

_logger = logging.getLogger("athena.tasks")

#: Outcome-claim text prefix; projections use it to identify task outcomes.
OUTCOME_CLAIM_PREFIX = "task_outcome:"


def _resource_refs(result: TaskResult) -> tuple[DependencyRef, ...]:
    """Build typed dependency refs from the result's mutation/artifact proof."""
    refs: list[DependencyRef] = []
    for mutation in result.mutations:
        refs.append(DependencyRef.workspace_path(str(mutation.resource)))
    for artifact in result.artifacts:
        refs.append(DependencyRef.artifact(str(artifact.id), artifact.hash))
    return tuple(refs)


def make_outcome_claim_observer(*, world_state_store: Any = None):
    """Build the finalize observer that records a typed outcome claim."""

    async def observe(task: object, result: TaskResult) -> None:
        await record_task_outcome_claim(task, result, world_state_store=world_state_store)

    return observe


async def record_task_outcome_claim(
    task: object,
    result: TaskResult,
    *,
    world_state_store: Any = None,
) -> None:
    """Record a current-validity claim after a successful finalization.

    Only COMPLETE outcomes produce a current claim. The claim cites the same
    resources the task mutated/produced, so the standard typed invalidation
    path flips it to STALE when those dependencies change.

    F3: task completion alone does not prove current outcome validity.
    Without an independent observation of the requested real-world condition,
    the claim is PENDING_OBSERVATION rather than VERIFIED.

    F8: a REQUIRED_OUTCOME delivery that has not proven receipt also prevents
    a VERIFIED claim; delivery success must be observed first.
    """
    if result.status is not TaskStatus.COMPLETE:
        return
    delivery_mode = getattr(getattr(task, "delivery", None), "mode", None)
    if delivery_mode is not None and str(getattr(delivery_mode, "value", delivery_mode)) == "REQUIRED_OUTCOME":
        # Required delivery is part of the intended outcome; the delivery
        # observer owns the VERIFIED promotion after receipt proof arrives.
        return
    if world_state_store is None:
        _logger.warning("task %s has no durable outcome-claim authority; skipping", result.task_id)
        return
    refs = _resource_refs(result)
    from athena.protocol.ids import new_id

    try:
        await world_state_store.save_claim(
            {
                "id": new_id("claim"),
                "task_id": result.task_id,
                "text": f"{OUTCOME_CLAIM_PREFIX}{result.task_id}",
                "status": "PENDING_OBSERVATION",
                "evidence": {
                    "kind": "task_outcome",
                    "task_id": result.task_id,
                    "status": result.status.value,
                    "mutation_ids": [m.id for m in result.mutations],
                    "artifact_uris": [a.uri for a in result.artifacts if getattr(a, "uri", None)],
                },
                "depends_on_paths": [],
                "depends_on": [ref.to_record() for ref in refs],
            }
        )
    except Exception as exc:  # noqa: BLE001 - claim loss is bookkeeping failure
        _logger.warning("could not record task outcome claim for %s: %s", result.task_id, exc)
