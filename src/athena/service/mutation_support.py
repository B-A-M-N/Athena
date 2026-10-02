"""Mutation-completion invalidation support for task-scoped world state."""

from __future__ import annotations

import logging
from collections.abc import Callable
from typing import Any

from athena.worldstate.dependencies import ClaimStatus, DependencyChange, DependencyKind
from athena.worldstate.invalidation import invalidation_reason

_logger = logging.getLogger("athena.service.mutation_support")

__all__ = ["MutationSupport"]


class MutationSupport:
    """Invalidate affected claims and project indexes after a canonical mutation."""

    def __init__(
        self,
        *,
        project_index: Callable[[], Any],
        world_states: Callable[[], dict[str, Any]],
        world_state_store: Callable[[], Any],
    ) -> None:
        self._project_index = project_index
        self._world_states = world_states
        self._world_state_store = world_state_store

    async def completed(
        self,
        task_id: str | None,
        resource: str,
        *,
        mutation_id: str | None = None,
        mutation_event_sequence: int | None = None,
        mutation_sequence: int | None = None,
    ) -> None:
        if not resource:
            return
        coordinator = self._project_index()
        if coordinator is not None:
            coordinator.mark_stale_for_paths([resource])
        changes = [DependencyChange(DependencyKind.WORKSPACE_PATH, str(resource))]
        store = self._world_state_store()
        if store is not None and task_id is not None:
            try:
                # Durable truth flips first.  A task may have mutated before
                # its world-state projection existed or hydrated.
                flipped_ids = set(
                    await store.invalidate_dependencies(
                        task_id,
                        changes,
                        mutation_id=mutation_id,
                        mutation_sequence=mutation_sequence,
                        mutation_event_sequence=mutation_event_sequence,
                    )
                )
            except Exception as exc:
                _logger.warning("durable claim invalidation failed: %s", exc)
                return
            for world_state in list(self._world_states().values()):
                if world_state.task_id != task_id:
                    continue
                reason = invalidation_reason(
                    changes,
                    mutation_id=mutation_id,
                    mutation_sequence=mutation_sequence,
                    mutation_event_sequence=mutation_event_sequence,
                )
                for claim in world_state.claims._claims.values():
                    if claim.id in flipped_ids and claim.status == ClaimStatus.VERIFIED:
                        claim.status = ClaimStatus.STALE
                        claim.invalidated_by.append(reason)
