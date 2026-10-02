"""Durable SQLite world-state claims/invariants over the state-owned schema (056)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from athena.state.database import Database
from athena.worldstate.dependencies import DependencyChange, DependencyKind
from athena.worldstate.invalidation import (
    _decode_invariant,
    _decode_invariant_result,
    claim_matches_changes,
    decode_claim_row,
    invalidation_reason,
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
            claim_id,
            record.get("task_id"),
            record.get("text"),
            record.get("status", "VERIFIED"),
            json.dumps(dict(record.get("evidence") or {})),
            encoded_refs,
            _now(),
        )
        await self._db.execute(
            "INSERT INTO claims(id, task_id, text, status, evidence, depends_on_paths, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET text=excluded.text, status=excluded.status,"
            " evidence=excluded.evidence, depends_on_paths=excluded.depends_on_paths",
            values,
        )
        # Normalized dependency relation (migration 060) is authoritative.
        await self._db.execute("DELETE FROM claim_dependencies WHERE claim_id = ?", (claim_id,))
        for ref in depends_on:
            if not isinstance(ref, dict):
                continue
            await self._db.execute(
                "INSERT OR IGNORE INTO claim_dependencies(claim_id, kind, reference, revision, digest)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    claim_id,
                    str(ref.get("kind") or ""),
                    str(ref.get("reference") or ""),
                    ref.get("revision"),
                    ref.get("digest"),
                ),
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
        """Atomically flip VERIFIED -> STALE for claims matching typed changes."""
        await self._ensure_schema()
        async with self._db.transaction(mode="IMMEDIATE"):
            # Normalized relation is the primary lookup path (audit item 19).
            dep_conditions = []
            dep_params: list[str] = []
            for change in changes:
                kind = str(
                    getattr(getattr(change, "kind", None), "value", getattr(change, "kind", ""))
                )
                dep_conditions.append("(kind = ? AND reference = ?)")
                dep_params.extend([kind, str(change.reference)])
            dep_where = " OR ".join(dep_conditions) if dep_conditions else "1=0"
            dep_rows = await self._db.fetch_all(
                "SELECT DISTINCT claim_id FROM claim_dependencies WHERE " + dep_where,
                dep_params,
            )
            dep_claim_ids = {str(row["claim_id"]) for row in dep_rows}

            rows = await self._db.fetch_all(
                "SELECT id, text, depends_on_paths FROM claims WHERE status = ?"
                + (" AND task_id = ?" if task_id is not None else ""),
                ("VERIFIED",) if task_id is None else ("VERIFIED", task_id),
            )
            flipped: list[str] = []
            updates: list[tuple[str]] = []
            records: list[tuple[str, str, str]] = []
            for row in rows:
                raw = row.get("depends_on_paths") or "[]"
                try:
                    decoded = json.loads(raw) if isinstance(raw, str) else list(raw)
                except (TypeError, ValueError):
                    decoded = []
                # Normalized relation match is sufficient; JSON fallback for legacy paths.
                if str(row["id"]) in dep_claim_ids:
                    pass  # normalized match, proceed
                elif not claim_matches_changes(decoded, changes):
                    continue
                reason = invalidation_reason(
                    changes,
                    mutation_id=mutation_id,
                    mutation_sequence=mutation_sequence,
                    mutation_event_sequence=mutation_event_sequence,
                )
                updates.append((row["id"],))
                records.append((row["id"], json.dumps(reason), _now()))
                flipped.append(row["id"])
            if updates:
                await self._db.executemany_raw(
                    "UPDATE claims SET status = 'STALE' WHERE id = ?", updates
                )
                await self._db.executemany_raw(
                    "INSERT INTO claim_invalidations(claim_id, reason, ts) VALUES (?, ?, ?)",
                    records,
                )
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
        """Atomically flip VERIFIED -> STALE for matching path claims."""
        changes = [DependencyChange(DependencyKind.WORKSPACE_PATH, str(p)) for p in paths]
        return await self.invalidate_dependencies(
            task_id,
            changes,
            mutation_id=mutation_id,
            mutation_sequence=mutation_sequence,
            mutation_event_sequence=mutation_event_sequence,
        )

    async def invalidate_all_tasks_dependencies(
        self,
        changes: list,
        *,
        mutation_id: str | None = None,
        mutation_sequence: int | None = None,
        mutation_event_sequence: int | None = None,
    ) -> list[str]:
        """Perform a deliberate global invalidation across all task scopes."""
        return await self.invalidate_dependencies(
            None,
            changes,
            mutation_id=mutation_id,
            mutation_sequence=mutation_sequence,
            mutation_event_sequence=mutation_event_sequence,
        )

    async def mark_contradicted(self, claim_id: str, because: str) -> bool:
        """Atomically mark one verified claim CONTRADICTED."""
        await self._ensure_schema()
        async with self._db.transaction(mode="IMMEDIATE") as _:
            row = await self._db.fetch_one("SELECT status FROM claims WHERE id = ?", (claim_id,))
            if row is None or row["status"] == "CONTRADICTED":
                return row is not None
            await self._db.execute_raw(
                "UPDATE claims SET status = 'CONTRADICTED' WHERE id = ?", (claim_id,)
            )
            await self._db.execute_raw(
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
                invariant_id,
                record.get("task_id"),
                str(record.get("description") or ""),
                json.dumps(dict(record.get("definition") or {})),
                1 if record.get("required", True) else 0,
                _now(),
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
                result_id,
                str(record["invariant_id"]),
                record.get("task_id"),
                1 if record.get("passed", False) else 0,
                record.get("error"),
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
        claim_rows = await self._db.fetch_all(
            "SELECT * FROM claims"
            + (" WHERE task_id = ?" if task_id is not None else "")
            + " ORDER BY created_at ASC, id ASC",
            () if task_id is None else (task_id,),
        )
        where = " WHERE c.task_id = ?" if task_id is not None else ""
        params = () if task_id is None else (task_id,)
        history_rows = await self._db.fetch_all(
            "SELECT c.id AS claim_id, ci.reason AS reason, ci.ts AS ts"
            " FROM claims c LEFT JOIN claim_invalidations ci ON ci.claim_id = c.id"
            + where
            + " ORDER BY c.created_at ASC, c.id ASC, ci.ts ASC",
            params,
        )
        grouped: dict[str, list[dict]] = {}
        for history_row in history_rows:
            if history_row.get("reason") is None:
                continue
            claim_id = str(history_row["claim_id"])
            try:
                reason = json.loads(history_row["reason"])
            except (TypeError, ValueError):
                reason = {"because": str(history_row["reason"])}
            grouped.setdefault(claim_id, []).append({**reason, "ts": history_row["ts"]})
        return [decode_claim_row(row, grouped.get(str(row["id"]), ())) for row in claim_rows]
