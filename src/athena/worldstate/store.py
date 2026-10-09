"""Durable SQLite world-state claims/invariants over the state-owned schema (056)."""

from __future__ import annotations

import json
from datetime import UTC, datetime

from athena.state.database import Database
from athena.worldstate.dependencies import DependencyChange, DependencyKind
from athena.worldstate.claim_persistence import read_claims, write_claim
from athena.worldstate.invalidation import (
    _decode_invariant,
    _decode_invariant_result,
)
from athena.worldstate.invalidation_transaction import invalidate_claims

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
        return await write_claim(self._db, record)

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
        return await invalidate_claims(
            self._db,
            changes,
            task_id=task_id,
            mutation_id=mutation_id,
            mutation_sequence=mutation_sequence,
            mutation_event_sequence=mutation_event_sequence,
        )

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
        """Atomically mark one currently-verified claim CONTRADICTED.

        Contradicting current truth is the narrow transition; stale claims must
        be re-verified or independently contradicted through a separate typed
        evidence boundary, not reused as a catch-all.
        """
        await self._ensure_schema()
        async with self._db.transaction(mode="IMMEDIATE") as _:
            row = await self._db.fetch_one("SELECT status FROM claims WHERE id = ?", (claim_id,))
            if row is None:
                return False
            if row["status"] == "CONTRADICTED":
                return True
            if row["status"] != "VERIFIED":
                return False
            await self._db.execute_raw(
                "UPDATE claims SET status = 'CONTRADICTED' WHERE id = ?", (claim_id,)
            )
            await self._db.execute_raw(
                "INSERT INTO claim_invalidations(claim_id, reason, ts) VALUES (?, ?, ?)",
                (claim_id, json.dumps({"because": because}), _now()),
            )
        return True

    async def verify_outcome_claim(
        self,
        claim_id: str,
        *,
        observation: dict,
        expected_dependency_revisions: dict[str, str] | None = None,
    ) -> str:
        """Delegate promotion to the extracted claim-verification boundary."""
        from athena.worldstate.promotion import verify_outcome_claim as _verify

        return await _verify(
            self._db,
            claim_id,
            observation=observation,
            expected_dependency_revisions=expected_dependency_revisions,
        )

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
        return await read_claims(self._db, task_id)
