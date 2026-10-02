"""Durable-first claim registry mixin for production world state."""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any

from athena.protocol.ids import new_id
from athena.worldstate.dependencies import (
    Claim,
    ClaimStatus,
    DependencyChange,
    DependencyKind,
    DependencyRef,
    dependency_matches,
)

if TYPE_CHECKING:  # pragma: no cover
    pass

__all__ = ["DurableClaimMixin"]

_logger = logging.getLogger("athena.worldstate")


class DurableClaimMixin:
    """Durable-first async methods for a claim registry with a store.

    Mixed into :class:`ClaimRegistry` at the production composition boundary
    so the durability contract is explicit without creating a second registry
    authority.  Store must be present; sync methods remain an explicitly
    ephemeral/test compatibility surface.
    """

    async def record_durable(
        self,
        *,
        text: str,
        evidence: dict,
        task_id: str | None = None,
        depends_on: tuple[DependencyRef, ...] = (),
        depends_on_paths: tuple[str, ...] = (),
    ) -> Claim:
        """Persist a new claim first, then publish the in-memory projection."""
        store = self._store
        if store is None:
            raise ValueError("record_durable requires a WorldStateStore")
        refs = tuple(depends_on or ())
        for path in (depends_on_paths or ()):
            refs = (*refs, DependencyRef.workspace_path(str(path)))
        claim = Claim(
            id=new_id("claim"),
            task_id=task_id,
            text=text,
            status=ClaimStatus.VERIFIED,
            evidence=dict(evidence),
            depends_on=refs,
        )
        if claim.task_id is not None:
            await store.save_claim(
                {
                    "id": claim.id,
                    "task_id": claim.task_id,
                    "text": claim.text,
                    "status": claim.status,
                    "evidence": claim.evidence,
                    "depends_on_paths": list(claim.depends_on_paths),
                    "depends_on": [ref.to_record() for ref in claim.depends_on],
                }
            )
        self._claims[claim.id] = claim
        return claim

    async def invalidate_dependencies_durable(
        self,
        changes: list[DependencyChange],
        *,
        mutation_id: str | None = None,
        mutation_sequence: int | None = None,
        mutation_event_sequence: int | None = None,
    ) -> list[Claim]:
        """Persist one batched store invalidation, then flip matching claims."""
        store = self._store
        if store is None:
            raise ValueError("invalidate_dependencies_durable requires a WorldStateStore")
        if not self._claims:
            task_ids = {None}
        else:
            task_ids = {claim.task_id for claim in self._claims.values()} or {None}
        flipped_ids: set[str] = set()
        for task_id in task_ids:
            flipped_ids.update(
                set(
                    await store.invalidate_dependencies(
                        task_id,
                        [c for c in changes],
                        mutation_id=mutation_id,
                        mutation_sequence=mutation_sequence,
                        mutation_event_sequence=mutation_event_sequence,
                    )
                )
            )
        flipped: list[Claim] = []
        for claim in self._claims.values():
            if claim.status != ClaimStatus.VERIFIED:
                continue
            has_typed = bool(claim.depends_on)
            path_changes = [c for c in changes if c.kind == DependencyKind.WORKSPACE_PATH]
            matched = not has_typed and bool(path_changes) or any(
                dependency_matches(ref, change)
                for ref in claim.depends_on
                for change in changes
            )
            if not matched:
                continue
            claim.status = ClaimStatus.STALE
            path_refs = sorted({
                c.reference for c in changes if c.kind == DependencyKind.WORKSPACE_PATH
            })
            reason: dict[str, Any] = {
                "dependencies": [
                    {"kind": c.kind.value if hasattr(c.kind, "value") else str(c.kind),
                     "reference": c.reference}
                    for c in changes
                ],
            }
            if path_refs:
                reason["paths"] = path_refs
            if mutation_id is not None:
                reason["mutation_id"] = mutation_id
            if mutation_sequence is not None:
                reason["mutation_sequence"] = mutation_sequence
            if mutation_event_sequence is not None:
                reason["mutation_event_sequence"] = mutation_event_sequence
            claim.invalidated_by.append(reason)
            flipped.append(claim)
            _logger.info("claim %s STALE (%s)", claim.id, claim.text[:60])
        return flipped

    async def contradict_durable(self, claim_id: str, because: str) -> Claim | None:
        """Persist a contradiction first, then publish the projection."""
        store = self._store
        if store is None:
            raise ValueError("contradict_durable requires a WorldStateStore")
        claim = self._claims.get(claim_id)
        if claim is None:
            return None
        await store.mark_contradicted(claim_id, because)
        claim.status = ClaimStatus.CONTRADICTED
        claim.invalidated_by.append({"because": because})
        return claim
