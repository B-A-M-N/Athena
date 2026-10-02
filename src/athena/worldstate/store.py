"""Durable SQLite world-state claims/invariants over the state-owned schema (056)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from athena.state.database import Database
from athena.worldstate.invalidation import (
    _decode_invariant,
    _decode_invariant_result,
    claim_matches_changes,
    decode_claim_row,
    invalidation_reason,
    paths_overlap,
)

__all__ = ["WorldStateStore"]


def _now() -> str:
    return datetime.now(UTC).isoformat()


class WorldStateStore:
    """SQLite-backed durability layer for :mod:`athena.worldstate.core`."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._migrated = False

    async def _ensure_schema(self) -> None:
        """Schema is owned by the canonical state migration system (item 7)."""
        self._migrated = True

    # -- writes -------------------------------------------------------------

    async def save_claim(self, record: dict) -> str:
        """Upsert one claim from a record-like dict (Claim or mapping)."""
        await self._ensure_schema()
        claim_id = str(record["id"])
        depends_on = record.get("depends_on") or ()
        if depends_on:
            encoded_refs = json.dumps(
                [ref if isinstance(ref, dict) else ref.to_record() for ref in depends_on]
            )
        else:  # legacy path strings
            encoded_refs = json.dumps([str(p) for p in record.get("depends_on_paths") or ()])
        values = (
            claim_id, record.get("task_id"), record.get("text"),
            record.get("status", "VERIFIED"), json.dumps(dict(record.get("evidence") or {})),
            encoded_refs, _now(),
        )
        await self._db.execute(
            "INSERT INTO claims(id, task_id, text, status, evidence, depends_on_paths, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET text=excluded.text, status=excluded.status,"
            " evidence=excluded.evidence, depends_on_paths=excluded.depends_on_paths",
            values,
        )
        return claim_id

    async def invalidate_dependencies(
        self,
        task_id: str | None,
        changes: list,
        *,
        mutation_id: str | None = None,
        mutation_sequence: int | None = None,
        mutation_event_sequence: int | None = None,
    ) -> list[str]:
        """Flip VERIFIED -> STALE for claims matching typed dependency changes."""
        await self._ensure_schema()
        rows = await self._db.fetch_all(
            "SELECT id, text, depends_on_paths FROM claims WHERE status = ?"
            + (" AND task_id = ?" if task_id is not None else ""),
            ("VERIFIED",) if task_id is None else ("VERIFIED", task_id),
        )
        flipped: list[str] = []
        for row in rows:
            raw = row.get("depends_on_paths") or "[]"
            try:
                decoded = json.loads(raw) if isinstance(raw, str) else list(raw)
            except (TypeError, ValueError):
                decoded = []
            if not claim_matches_changes(decoded, changes):
                continue
            reason = invalidation_reason(
                changes,
                mutation_id=mutation_id,
                mutation_sequence=mutation_sequence,
                mutation_event_sequence=mutation_event_sequence,
            )
            await self._db.execute("UPDATE claims SET status = 'STALE' WHERE id = ?", (row["id"],))
            await self._db.execute(
                "INSERT INTO claim_invalidations(claim_id, reason, ts) VALUES (?, ?, ?)",
                (row["id"], json.dumps(reason), _now()),
            )
            flipped.append(row["id"])
        return flipped

    async def invalidate_for_paths(
        self,
        task_id: str | None,
        paths: list[str],
        *,
        mutation_id: str | None = None,
        mutation_sequence: int | None = None,
        mutation_event_sequence: int | None = None,
    ) -> list[str]:
        """Flip VERIFIED -> STALE for matching claims; return flipped ids."""
        await self._ensure_schema()
        rows = await self._db.fetch_all(
            "SELECT id, text, depends_on_paths FROM claims WHERE status = ?"
            + (" AND task_id = ?" if task_id is not None else ""),
            ("VERIFIED",) if task_id is None else ("VERIFIED", task_id),
        )
        flipped: list[str] = []
        for row in rows:
            try:
                patterns = tuple(json.loads(row.get("depends_on_paths") or "[]"))
            except (TypeError, ValueError):
                patterns = ()
            if not any(paths_overlap(patterns, p) for p in paths):
                continue
            reason = invalidation_reason(
                [], mutation_id=mutation_id, mutation_sequence=mutation_sequence,
                mutation_event_sequence=mutation_event_sequence,
            )
            reason["paths"] = sorted(paths)
            await self._db.execute("UPDATE claims SET status = 'STALE' WHERE id = ?", (row["id"],))
            await self._db.execute(
                "INSERT INTO claim_invalidations(claim_id, reason, ts) VALUES (?, ?, ?)",
                (row["id"], json.dumps(reason), _now()),
            )
            flipped.append(row["id"])
        return flipped

    async def mark_contradicted(self, claim_id: str, because: str) -> bool:
        """Mark one claim CONTRADICTED; returns False if unknown/not verified."""
        await self._ensure_schema()
        row = await self._db.fetch_one("SELECT status FROM claims WHERE id = ?", (claim_id,))
        if row is None or row["status"] == "CONTRADICTED":
            return row is not None
        await self._db.execute(
            "UPDATE claims SET status = 'CONTRADICTED' WHERE id = ?", (claim_id,)
        )
        await self._db.execute(
            "INSERT INTO claim_invalidations(claim_id, reason, ts) VALUES (?, ?, ?)",
            (claim_id, json.dumps({"because": because}), _now()),
        )
        return True

    async def save_invariant(self, record: dict) -> str:
        """Persist a declarative invariant definition."""
        await self._ensure_schema()
        invariant_id = str(record["id"])
        await self._db.execute(
            "INSERT INTO invariants(id, task_id, description, definition, required, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET description=excluded.description,"
            " definition=excluded.definition, required=excluded.required",
            (
                invariant_id, record.get("task_id"), str(record.get("description") or ""),
                json.dumps(dict(record.get("definition") or {})),
                1 if record.get("required", True) else 0, _now(),
            ),
        )
        return invariant_id

    async def record_invariant_result(self, record: dict) -> str:
        """Append one immutable invariant check result."""
        await self._ensure_schema()
        result_id = str(record.get("id") or "")
        if not result_id:
            raise ValueError("invariant result requires id")
        await self._db.execute(
            "INSERT INTO invariant_results(id, invariant_id, task_id, passed, error,"
            " details, checked_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                result_id, str(record["invariant_id"]), record.get("task_id"),
                1 if record.get("passed", False) else 0, record.get("error"),
                json.dumps(dict(record.get("details") or {})),
                str(record.get("checked_at") or _now()),
            ),
        )
        return result_id

    async def invariants_for_task(self, task_id: str) -> list[dict]:
        await self._ensure_schema()
        rows = await self._db.fetch_all(
            "SELECT * FROM invariants WHERE task_id = ? ORDER BY created_at ASC, id ASC",
            (task_id,),
        )
        return [_decode_invariant(row) for row in rows]

    async def invariant_results_for_task(self, task_id: str) -> list[dict]:
        await self._ensure_schema()
        rows = await self._db.fetch_all(
            "SELECT * FROM invariant_results WHERE task_id = ? ORDER BY checked_at ASC, id ASC",
            (task_id,),
        )
        return [_decode_invariant_result(row) for row in rows]

    # -- reads ----------------------------------------------------------------

    async def claims_for_task(self, task_id: str | None = None) -> list[dict]:
        await self._ensure_schema()
        rows = await self._db.fetch_all(
            "SELECT * FROM claims"
            + (" WHERE task_id = ?" if task_id is not None else "")
            + " ORDER BY created_at ASC, id ASC",
            () if task_id is None else (task_id,),
        )
        claim_ids = [row["id"] for row in rows]
        histories = (
            await self._db.fetch_all(
                "SELECT claim_id, reason, ts FROM claim_invalidations"
                + " WHERE claim_id IN (" + ",".join("?" * len(claim_ids)) + ")"
                + " ORDER BY ts ASC",
                claim_ids,
            )
            if claim_ids else []
        )
        grouped: dict[str, list[dict]] = {}
        for item in histories:
            grouped.setdefault(str(item["claim_id"]), []).append(
                {**json.loads(item["reason"]), "ts": item["ts"]}
            )
        return [decode_claim_row(row, grouped.get(row["id"], ())) for row in rows]



