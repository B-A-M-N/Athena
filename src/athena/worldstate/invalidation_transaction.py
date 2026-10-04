"""Atomic VERIFIED -> STALE claim invalidation transaction.

Split out of :mod:`athena.worldstate.store` at a real ownership boundary:
the store owns *persistence* of claims and invariants, while this module owns
the single invalidation transaction and the reason projection it records.

Both the normalized relation and the legacy decoded envelope are consulted
here so that a claim written before the relation existed is invalidated by
exactly the same rules as one written through the store.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

from athena.worldstate.dependencies import DependencyChange
from athena.worldstate.dependency_relation import (
    build_relation_match,
    select_matching_claim_ids,
)
from athena.worldstate.invalidation import claim_matches_changes, invalidation_reason


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def invalidate_claims(
    db: Any,
    changes: Sequence[DependencyChange],
    *,
    task_id: str | None,
    mutation_id: str | None = None,
    mutation_sequence: int | None = None,
    mutation_event_sequence: int | None = None,
) -> list[str]:
    """Flip every matching VERIFIED claim to STALE inside one transaction.

    The normalized ``claim_dependencies`` relation is the authoritative
    index; claims with no relation coverage fall back to their typed JSON
    projection.  Returns every flipped claim id, regardless of which path
    matched.
    """
    match = build_relation_match(changes)
    async with db.transaction(mode="IMMEDIATE"):
        matched = await select_matching_claim_ids(db, match, task_id=task_id)
        uncovered = await _fetch_uncovered(db, task_id=task_id)
        legacy_matched = await _match_legacy(uncovered, changes)
        return await _flip(
            db,
            sorted(matched | legacy_matched),
            changes,
            mutation_id=mutation_id,
            mutation_sequence=mutation_sequence,
            mutation_event_sequence=mutation_event_sequence,
        )


async def _fetch_uncovered(db: Any, *, task_id: str | None) -> list[dict]:
    """VERIFIED claims with no normalized relation rows."""
    return await db.fetch_all_raw(
        "SELECT id, text, depends_on_paths FROM claims"
        " WHERE status = 'VERIFIED'"
        + (" AND task_id = ?" if task_id is not None else "")
        + " AND id NOT IN (SELECT claim_id FROM claim_dependencies)",
        () if task_id is None else (str(task_id),),
    )


async def _match_legacy(rows: Sequence[dict], changes: Sequence[DependencyChange]) -> set[str]:
    """Decode only claims the relation index could not cover."""
    matched: set[str] = set()
    for row in rows:
        raw = row.get("depends_on_paths") or "[]"
        try:
            decoded = json.loads(raw) if isinstance(raw, str) else list(raw)
        except (TypeError, ValueError):
            decoded = []
        if claim_matches_changes(decoded, list(changes)):
            matched.add(str(row["id"]))
    return matched


async def _flip(
    db: Any,
    claim_ids: Sequence[str],
    changes: Sequence[DependencyChange],
    *,
    mutation_id: str | None,
    mutation_sequence: int | None,
    mutation_event_sequence: int | None,
) -> list[str]:
    """Persist the status flip and its forensic reason together."""
    if not claim_ids:
        return []
    reason = json.dumps(
        invalidation_reason(
            list(changes),
            mutation_id=mutation_id,
            mutation_sequence=mutation_sequence,
            mutation_event_sequence=mutation_event_sequence,
        )
    )
    now = _now()
    await db.executemany_raw(
        "UPDATE claims SET status = 'STALE' WHERE id = ?",
        [(claim_id,) for claim_id in claim_ids],
    )
    await db.executemany_raw(
        "INSERT INTO claim_invalidations(claim_id, reason, ts) VALUES (?, ?, ?)",
        [(claim_id, reason, now) for claim_id in claim_ids],
    )
    return list(claim_ids)
