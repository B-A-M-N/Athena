"""Durable storage for world-state claims.

Thin async wrapper over the canonical ``state`` migration schema (056). The
store consumes migrated tables and never bootstraps its own schema. Typed
``DependencyRef`` records are persisted in the claim row's ``depends_on``
JSON column when present; legacy ``depends_on_paths`` remain supported for
existing deployments.

Path-prefix semantics intentionally match ``core._paths_overlap`` so a
persisted flip agrees with what the in-memory registry would decide.
"""

from __future__ import annotations

import json
from datetime import UTC, datetime

from athena.state.database import Database

__all__ = ["WorldStateStore"]


def _now() -> str:
    return datetime.now(UTC).isoformat()


class WorldStateStore:
    """SQLite-backed durability layer for :mod:`athena.worldstate.core`."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._migrated = False

    async def _ensure_schema(self) -> None:
        """Schema is owned by the canonical state migration system (item 7).

        The world-state store consumes the migrated schema; it does not
        create or evolve tables itself.
        """
        self._migrated = True

    # -- writes -------------------------------------------------------------

    async def save_claim(self, record: dict) -> str:
        """Upsert one claim from a record-like dict (Claim or mapping)."""
        await self._ensure_schema()
        claim_id = str(record["id"])
        depends_on = record.get("depends_on") or ()
        if depends_on:
            encoded_refs = json.dumps(
                [
                    ref if isinstance(ref, dict) else ref.to_record()
                    for ref in depends_on
                ]
            )
        else:
            # Legacy record with only paths: keep path strings for backward
            # compatibility with existing durable rows.
            encoded_refs = json.dumps(
                [str(p) for p in (record.get("depends_on_paths") or ())]
            )
        await self._db.execute(
            "INSERT INTO claims(id, task_id, text, status, evidence,"
            " depends_on_paths, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)"
            " ON CONFLICT(id) DO UPDATE SET"
            " text=excluded.text, status=excluded.status,"
            " evidence=excluded.evidence, depends_on_paths=excluded.depends_on_paths",
            (
                claim_id,
                record.get("task_id"),
                record.get("text"),
                record.get("status", "VERIFIED"),
                json.dumps(dict(record.get("evidence") or {})),
                encoded_refs,
                _now(),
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
            changed = False
            for change in changes:
                kind_value = getattr(getattr(change, "kind", None), "value", None) or str(getattr(change, "kind", ""))
                reference = str(getattr(change, "reference", ""))
                for item in decoded:
                    if isinstance(item, dict):
                        item_kind = str(item.get("kind") or "")
                        item_ref = str(item.get("reference") or "")
                        if item_kind != kind_value:
                            continue
                        if item_kind == "workspace_path":
                            # Prefix matching matches core._dependency_matches.
                            if item_ref and item_ref != "*":
                                match = reference == item_ref or reference.startswith(item_ref.rstrip("/") + "/")
                            else:
                                match = True
                        else:
                            match = item_ref == reference
                        if match:
                            changed = True
                            break
                    elif str(item) == reference:
                        changed = True
                        break
                if changed:
                    break
            if not changed:
                continue
            path_refs = sorted({
                str(getattr(c, "reference", ""))
                for c in changes
                if str(getattr(getattr(c, "kind", None), "value", getattr(c, "kind", ""))) == "workspace_path"
            })
            reason: dict[str, object] = {
                "dependencies": [
                    {"kind": str(getattr(getattr(c, "kind", None), "value", getattr(c, "kind", ""))), "reference": str(getattr(c, "reference", ""))}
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
            if not any(_paths_overlap(patterns, p) for p in paths):
                continue
            reason: dict[str, object] = {"paths": sorted(paths)}
            if mutation_id is not None:
                reason["mutation_id"] = mutation_id
            if mutation_sequence is not None:
                reason["mutation_sequence"] = mutation_sequence
            if mutation_event_sequence is not None:
                reason["mutation_event_sequence"] = mutation_event_sequence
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
        if row is None:
            return False
        if row["status"] == "CONTRADICTED":
            return True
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
        for row in rows:
            row["required"] = bool(row.get("required", 0))
            try:
                row["definition"] = json.loads(row.get("definition") or "{}")
            except (TypeError, ValueError):
                row["definition"] = {}
        return rows

    async def invariant_results_for_task(self, task_id: str) -> list[dict]:
        await self._ensure_schema()
        rows = await self._db.fetch_all(
            "SELECT * FROM invariant_results WHERE task_id = ? ORDER BY checked_at ASC, id ASC",
            (task_id,),
        )
        for row in rows:
            row["passed"] = bool(row.get("passed", 0))
            try:
                row["details"] = json.loads(row.get("details") or "{}")
            except (TypeError, ValueError):
                row["details"] = {}
        return rows

    # -- reads ----------------------------------------------------------------

    async def claims_for_task(self, task_id: str | None = None) -> list[dict]:
        await self._ensure_schema()
        rows = await self._db.fetch_all(
            "SELECT * FROM claims"
            + (" WHERE task_id = ?" if task_id is not None else "")
            + " ORDER BY created_at ASC, id ASC",
            () if task_id is None else (task_id,),
        )
        out = []
        for r in rows:
            rec = dict(r)
            rec["evidence"] = json.loads(rec.get("evidence") or "{}")
            raw_deps = rec.get("depends_on_paths") or "[]"
            decoded = json.loads(raw_deps) if isinstance(raw_deps, str) else list(raw_deps)
            # Typed refs are dicts; legacy paths are plain strings.
            typed = [item for item in decoded if isinstance(item, dict)]
            paths = [str(item) for item in decoded if not isinstance(item, dict)]
            rec["depends_on_paths"] = tuple(paths)
            rec["depends_on"] = tuple(typed)
            invalidations = await self._db.fetch_all(
                "SELECT reason, ts FROM claim_invalidations WHERE claim_id = ? ORDER BY ts ASC",
                (rec["id"],),
            )
            rec["invalidated_by"] = [
                {**json.loads(i["reason"]), "ts": i["ts"]} for i in invalidations
            ]
            out.append(rec)
        return out


def _paths_overlap(patterns: tuple, path: str) -> bool:
    """Local re-implementation of core._paths_overlap semantics."""
    if not patterns:
        return True  # unscoped claim depends on the whole workspace
    for pat in patterns:
        if isinstance(pat, dict):
            # Typed DependencyRef: only workspace-path kinds participate in
            # path-prefix invalidation.
            if str(pat.get("kind") or "") != "workspace_path":
                continue
            pat = str(pat.get("reference") or "")
        if not pat or pat == "*":
            return True
        if path == pat or path.startswith(pat.rstrip("/") + "/"):
            return True
    return False
