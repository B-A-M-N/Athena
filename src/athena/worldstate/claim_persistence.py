"""Atomic claim upsert and read projection.

Split out of :mod:`athena.worldstate.store` at the persistence boundary: the
store remains the world-state authority facade, while this module owns the
claim row write (claim envelope plus normalized dependency relation, in one
transaction) and the claim read projection with its invalidation history.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

from athena.worldstate.dependency_relation import (
    decode_claim_dependencies,
    encode_depends_on_json,
    relation_rows_for_record,
)
from athena.worldstate.invalidation import decode_claim_row

__all__ = ["read_claims", "write_claim"]


def _now() -> str:
    return datetime.now(UTC).isoformat()


async def write_claim(db: Any, record: dict) -> str:
    """Upsert one claim and its normalized dependency relation atomically."""
    claim_id = str(record["id"])
    # Both envelopes decode to the same typed refs.  The relation is the
    # authoritative invalidation index, so the legacy string-path form must
    # write relation rows too; otherwise those claims are invisible to every
    # JOIN-matched invalidation.
    refs = decode_claim_dependencies(record)
    values = (
        claim_id,
        record.get("task_id"),
        record.get("text"),
        record.get("status", "VERIFIED"),
        json.dumps(dict(record.get("evidence") or {})),
        encode_depends_on_json(refs),
        _now(),
    )
    rows = relation_rows_for_record(claim_id, refs)
    async with db.transaction(mode="IMMEDIATE"):
        await db.execute_raw(
            "INSERT INTO claims(id, task_id, text, status, evidence, depends_on_paths, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET text=excluded.text,"
            " evidence=excluded.evidence, depends_on_paths=excluded.depends_on_paths,"
            " status=CASE"
            "   WHEN claims.status = 'PENDING_OBSERVATION' AND excluded.status IN"
            "        ('VERIFIED', 'STALE', 'CONTRADICTED') THEN excluded.status"
            "   WHEN claims.status IN ('VERIFIED', 'STALE', 'CONTRADICTED') AND excluded.status ="
            "        'PENDING_OBSERVATION' THEN claims.status"
            "   ELSE excluded.status"
            " END",
            values,
        )
        # The normalized relation (migration 060) is authoritative and is
        # replaced wholesale so a narrowed claim stops claiming old deps.
        await db.execute_raw("DELETE FROM claim_dependencies WHERE claim_id = ?", (claim_id,))
        if rows:
            await db.executemany_raw(
                "INSERT OR IGNORE INTO claim_dependencies"
                "(claim_id, kind, reference, revision, digest) VALUES (?, ?, ?, ?, ?)",
                rows,
            )
    return claim_id


async def read_claims(db: Any, task_id: str | None = None) -> list[dict]:
    """Project claims with their durable invalidation history."""
    claim_rows = await db.fetch_all(
        "SELECT * FROM claims"
        + (" WHERE task_id = ?" if task_id is not None else "")
        + " ORDER BY created_at ASC, id ASC",
        () if task_id is None else (task_id,),
    )
    where = " WHERE c.task_id = ?" if task_id is not None else ""
    params = () if task_id is None else (task_id,)
    history_rows = await db.fetch_all(
        "SELECT c.id AS claim_id, ci.reason AS reason, ci.ts AS ts"
        " FROM claims c LEFT JOIN claim_invalidations ci ON ci.claim_id = c.id"
        + where
        + " ORDER BY c.created_at ASC, c.id ASC, ci.ts ASC",
        params,
    )
    grouped: dict[str, list[dict]] = {}
    for row in history_rows:
        if row.get("reason") is None:
            continue
        claim_id = str(row["claim_id"])
        try:
            reason = json.loads(row["reason"])
        except (TypeError, ValueError):
            reason = {"because": str(row["reason"])}
        grouped.setdefault(claim_id, []).append({**reason, "ts": row["ts"]})
    return [decode_claim_row(row, grouped.get(str(row["id"]), ())) for row in claim_rows]
