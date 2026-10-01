"""Durable checkpoint-ref store over the canonical state migrations.

Owns ownership/refcount/terminal-state truth in migration 059 rather than
refs.json. The CheckpointManager consumes this port; filesystem refs.json
remains as a compatibility fallback when no store is injected.
"""

from __future__ import annotations

import json
from typing import Any

from athena.state.database import Database

__all__ = ["CheckpointRefStore"]


class CheckpointRefStore:
    """Durable checkpoint ownership records (migration 059)."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def load(self) -> dict[str, dict[str, Any]]:
        """Return all ref records keyed by checkpoint_id."""
        rows = await self._db.fetch_all("SELECT * FROM checkpoint_refs")
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            out[str(row["checkpoint_id"])] = {
                "refcount": int(row.get("refcount") or 0),
                "owners": list(json.loads(row.get("owners") or "[]")),
                "terminal_state": row.get("terminal_state"),
                "created_at": row.get("created_at"),
                "last_used_at": row.get("last_used_at"),
            }
        return out

    async def upsert(self, checkpoint_id: str, record: dict[str, Any]) -> None:
        """Persist one ref record."""
        await self._db.execute(
            "INSERT INTO checkpoint_refs(checkpoint_id, refcount, owners,"
            " terminal_state, created_at, last_used_at)"
            " VALUES (?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(checkpoint_id) DO UPDATE SET"
            " refcount=excluded.refcount, owners=excluded.owners,"
            " terminal_state=excluded.terminal_state, last_used_at=excluded.last_used_at",
            (
                checkpoint_id,
                int(record.get("refcount") or 0),
                json.dumps(list(record.get("owners") or [])),
                record.get("terminal_state"),
                record.get("created_at"),
                record.get("last_used_at"),
            ),
        )

    async def delete(self, checkpoint_id: str) -> None:
        await self._db.execute(
            "DELETE FROM checkpoint_refs WHERE checkpoint_id = ?", (checkpoint_id,)
        )
