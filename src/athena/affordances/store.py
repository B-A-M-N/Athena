"""Durable records for promoted generated capabilities.

Task-local machinery is intentionally not stored here. Project/user records
are persisted with their source, hashes, validation proof, and scope so the
service can rehydrate them after restart without trusting an opaque closure.
"""

from __future__ import annotations

import json
from typing import List

from athena.affordances.models import AffordanceScope, GeneratedCapability
from athena.protocol.messages import utcnow
from athena.state.database import Database


class GeneratedCapabilityStore:
    """SQLite-backed store for project and user generated machinery."""

    def __init__(self, db: Database) -> None:
        self._db = db
        self._ready = False

    async def _ensure(self) -> None:
        if self._ready:
            return
        await self._db.execute(
            "CREATE TABLE IF NOT EXISTS generated_capabilities ("
            "id TEXT PRIMARY KEY, scope TEXT NOT NULL, owner TEXT NOT NULL, "
            "project_scope TEXT, user_scope TEXT, definition TEXT NOT NULL, "
            "created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
            "enabled INTEGER NOT NULL DEFAULT 1)"
        )
        await self._db.execute(
            "CREATE INDEX IF NOT EXISTS idx_generated_scope_owner "
            "ON generated_capabilities(scope, owner)"
        )
        await self._db.execute(
            "CREATE TABLE IF NOT EXISTS generated_active_families ("
            "scope TEXT NOT NULL, owner TEXT NOT NULL, family_id TEXT NOT NULL, "
            "capability_id TEXT NOT NULL, revision INTEGER NOT NULL, "
            "PRIMARY KEY(scope, owner, family_id))"
        )
        # Backfill the normalized active-family index for databases created by
        # earlier releases. Existing duplicate rows are left untouched for
        # auditability; the newest active revision is retained by the CAS
        # index until an explicit successor resolves the family.
        rows = await self._db.fetch_all(
            "SELECT scope, owner, id, definition FROM generated_capabilities"
        )
        backfill: list[tuple[str, str, str, int, str]] = []
        for row in rows:
            definition = json.loads(row["definition"])
            if str(definition.get("lifecycle_state") or "").upper() in {
                "SUPERSEDED",
                "DEPRECATED",
            }:
                continue
            family_id = str(definition.get("family_id") or "")
            if not family_id:
                continue
            backfill.append(
                (
                    str(row["scope"]),
                    str(row["owner"]),
                    family_id,
                    int(definition.get("revision") or 1),
                    str(row["id"]),
                )
            )
        # Retain the newest active revision when repairing a database that
        # predates the normalized family index. The primary key then makes
        # the choice deterministic even if legacy rows were inserted in an
        # arbitrary order.
        backfill.sort(key=lambda item: (item[0], item[1], item[2], -item[3], item[4]))
        for scope, owner, family_id, revision, capability_id in backfill:
            await self._db.execute(
                "INSERT OR IGNORE INTO generated_active_families "
                "(scope, owner, family_id, capability_id, revision) VALUES (?, ?, ?, ?, ?)",
                (
                    scope,
                    owner,
                    family_id,
                    capability_id,
                    revision,
                ),
            )
        self._ready = True

    async def save(self, capability: GeneratedCapability, *, owner: str) -> None:
        if capability.scope not in {
            AffordanceScope.CANDIDATE,
            AffordanceScope.PROJECT,
            AffordanceScope.USER,
        }:
            raise ValueError("only candidate/project/user generated capabilities are durable")
        if not owner:
            raise ValueError("durable generated capability requires an owner")
        if capability.scope is AffordanceScope.PROJECT and capability.project_scope not in (
            None,
            owner,
        ):
            raise ValueError("project capability owner does not match project_scope")
        if capability.scope is AffordanceScope.USER and capability.user_scope not in (None, owner):
            raise ValueError("user capability owner does not match user_scope")
        if capability.scope is AffordanceScope.CANDIDATE and capability.task_scope not in (
            None,
            owner,
        ):
            raise ValueError("candidate owner does not match task_scope")
        await self._ensure()
        existing = await self._db.fetch_one(
            "SELECT scope, owner, definition FROM generated_capabilities WHERE id = ?",
            (capability.id,),
        )
        promoting_candidate = (
            existing is not None
            and existing["scope"] == AffordanceScope.CANDIDATE.value
            and capability.scope
            in {
                AffordanceScope.PROJECT,
                AffordanceScope.USER,
            }
            and str(capability.provenance.get("task_id") or capability.task_scope or "")
            == existing["owner"]
        )
        if (
            existing is not None
            and not (existing["scope"] == capability.scope.value and existing["owner"] == owner)
            and not promoting_candidate
        ):
            raise ValueError(f"generated capability {capability.id} is owned by another scope")

        now = utcnow().isoformat()
        definition = capability.to_record()
        if promoting_candidate and existing is not None:
            previous = json.loads(existing["definition"])
            history = list(previous.get("lifecycle_history") or ())
            history.append(
                {
                    "event": "lifecycle_transition",
                    "from": previous.get("lifecycle_state", "CANDIDATE"),
                    "to": capability.lifecycle_state,
                    "reason": "explicit promotion",
                    "at": now,
                }
            )
            definition["lifecycle_history"] = history[-100:]
        elif existing is not None:
            # Repeated candidate/proof saves must not erase the durable
            # lifecycle trail carried by the prior upsert.  Avoid duplicating
            # an identical event while retaining newer usage-bearing records.
            previous = json.loads(existing["definition"])
            history = list(previous.get("lifecycle_history") or ())
            for event in definition.get("lifecycle_history") or ():
                if not history or dict(event) != dict(history[-1]):
                    history.append(dict(event))
            definition["lifecycle_history"] = history[-100:]
        if capability.scope is AffordanceScope.PROJECT:
            definition["project_scope"] = capability.project_scope or owner
        elif capability.scope is AffordanceScope.USER:
            definition["user_scope"] = capability.user_scope or owner
        else:
            definition["task_scope"] = capability.task_scope or owner
        definition["provenance"] = {
            **dict(capability.provenance),
            "owner": owner,
        }
        if not definition.get("lifecycle_history") and capability.lifecycle_state != "DRAFT":
            definition["lifecycle_history"] = [
                {
                    "event": "lifecycle_started",
                    "state": capability.lifecycle_state,
                    "owner": owner,
                    "at": now,
                }
            ]
        predecessors: list[tuple[str, dict]] = []
        for predecessor_id in capability.supersedes:
            if predecessor_id == capability.id:
                continue
            predecessor_row = await self._db.fetch_one(
                "SELECT scope, owner, definition FROM generated_capabilities WHERE id = ?",
                (predecessor_id,),
            )
            if predecessor_row is None:
                raise ValueError(
                    f"generated capability {capability.id} names missing predecessor "
                    f"{predecessor_id}"
                )
            if (
                predecessor_row["scope"] != capability.scope.value
                or predecessor_row["owner"] != owner
            ):
                raise ValueError(
                    f"generated capability {capability.id} predecessor {predecessor_id} "
                    "is outside the owner boundary"
                )
            predecessor = json.loads(predecessor_row["definition"])
            previous_family = str(predecessor.get("family_id") or "")
            if previous_family and capability.family_id and previous_family != capability.family_id:
                raise ValueError(
                    f"generated capability {capability.id} cannot supersede a different family"
                )
            previous_revision = int(predecessor.get("revision") or 1)
            if capability.parent_revision != previous_revision:
                raise ValueError(
                    f"generated capability {capability.id} must name predecessor revision "
                    f"{previous_revision}"
                )
            if capability.revision <= previous_revision:
                raise ValueError(
                    f"generated capability {capability.id} must advance predecessor revision "
                    f"{previous_revision}"
                )
            predecessors.append((predecessor_id, predecessor))

        # Activation is one database transaction: the replacement becomes
        # visible in the same commit that removes each predecessor from the
        # active revision set. Superseded definitions stay enabled for audit
        # history and explicit rollback inspection.
        async with self._db.transaction(mode="IMMEDIATE") as db:
            # Re-read the predecessor and active family while holding the
            # write lock. The earlier read is only a fast validation; it must
            # not decide a successor after another writer has committed.
            fresh_predecessors: list[tuple[str, dict]] = []
            for predecessor_id in capability.supersedes:
                if predecessor_id == capability.id:
                    continue
                predecessor_row = await db.fetch_one_raw(
                    "SELECT scope, owner, definition FROM generated_capabilities WHERE id = ?",
                    (predecessor_id,),
                )
                if predecessor_row is None:
                    raise ValueError(
                        f"generated capability {capability.id} names missing predecessor "
                        f"{predecessor_id}"
                    )
                if (
                    predecessor_row["scope"] != capability.scope.value
                    or predecessor_row["owner"] != owner
                ):
                    raise ValueError(
                        f"generated capability {capability.id} predecessor {predecessor_id} "
                        "is outside the owner boundary"
                    )
                predecessor = json.loads(predecessor_row["definition"])
                previous_family = str(predecessor.get("family_id") or "")
                if (
                    previous_family
                    and capability.family_id
                    and previous_family != capability.family_id
                ):
                    raise ValueError(
                        f"generated capability {capability.id} cannot supersede a different family"
                    )
                previous_revision = int(predecessor.get("revision") or 1)
                if capability.parent_revision != previous_revision:
                    raise ValueError(
                        f"generated capability {capability.id} must name predecessor revision "
                        f"{previous_revision}"
                    )
                if capability.revision <= previous_revision:
                    raise ValueError(
                        f"generated capability {capability.id} must advance predecessor revision "
                        f"{previous_revision}"
                    )
                fresh_predecessors.append((predecessor_id, predecessor))
            predecessors = fresh_predecessors

            active_row = await db.fetch_one_raw(
                "SELECT capability_id, revision FROM generated_active_families "
                "WHERE scope = ? AND owner = ? AND family_id = ?",
                (capability.scope.value, owner, capability.family_id),
            )
            if active_row is not None and active_row["capability_id"] != capability.id:
                active_id = str(active_row["capability_id"])
                if active_id not in capability.supersedes:
                    raise ValueError(
                        "stale generated capability successor: active family revision "
                        f"{active_id} is not the declared predecessor"
                    )
            for predecessor_id, predecessor in predecessors:
                history = list(predecessor.get("lifecycle_history") or ())
                history.append(
                    {
                        "event": "lifecycle_transition",
                        "from": predecessor.get("lifecycle_state", "ACTIVE"),
                        "to": "SUPERSEDED",
                        "replacement": capability.id,
                        "at": now,
                    }
                )
                predecessor.update(
                    {
                        "lifecycle_state": "SUPERSEDED",
                        "active_revision": capability.revision,
                        "superseded_by": capability.id,
                        "lifecycle_history": history[-100:],
                    }
                )
                await db.execute_raw(
                    "UPDATE generated_capabilities SET definition = ?, updated_at = ? WHERE id = ?",
                    (json.dumps(predecessor, sort_keys=True), now, predecessor_id),
                )
            await db.execute_raw(
                "DELETE FROM generated_active_families WHERE scope = ? AND owner = ? "
                "AND family_id = ? AND capability_id IN ("
                + ",".join("?" for _ in predecessors)
                + ")"
                if predecessors
                else "DELETE FROM generated_active_families WHERE 1 = 0",
                (capability.scope.value, owner, capability.family_id, *[p[0] for p in predecessors])
                if predecessors
                else (),
            )
            await db.execute_raw(
                "INSERT INTO generated_capabilities("
                "id, scope, owner, project_scope, user_scope, definition, "
                "created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
                "ON CONFLICT(id) DO UPDATE SET scope=excluded.scope, "
                "owner=excluded.owner, project_scope=excluded.project_scope, "
                "user_scope=excluded.user_scope, definition=excluded.definition, "
                "updated_at=excluded.updated_at",
                (
                    capability.id,
                    capability.scope.value,
                    owner,
                    (capability.project_scope or owner)
                    if capability.scope is AffordanceScope.PROJECT
                    else None,
                    (capability.user_scope or owner)
                    if capability.scope is AffordanceScope.USER
                    else None,
                    json.dumps(definition, sort_keys=True),
                    now,
                    now,
                ),
            )
            if capability.lifecycle_state not in {"SUPERSEDED", "DEPRECATED"}:
                await db.execute_raw(
                    "INSERT INTO generated_active_families "
                    "(scope, owner, family_id, capability_id, revision) VALUES (?, ?, ?, ?, ?) "
                    "ON CONFLICT(scope, owner, family_id) DO UPDATE SET "
                    "capability_id=excluded.capability_id, revision=excluded.revision",
                    (
                        capability.scope.value,
                        owner,
                        capability.family_id,
                        capability.id,
                        capability.revision,
                    ),
                )

    async def revert_canary(
        self,
        canary_id: str,
        predecessor_id: str,
        *,
        owner: str,
    ) -> GeneratedCapability:
        """Atomically restore a predecessor over a durable canary family."""
        await self._ensure()
        async with self._db.transaction(mode="IMMEDIATE") as db:
            canary_row = await db.fetch_one_raw(
                "SELECT scope, owner, definition FROM generated_capabilities WHERE id = ?",
                (canary_id,),
            )
            predecessor_row = await db.fetch_one_raw(
                "SELECT scope, owner, definition FROM generated_capabilities WHERE id = ?",
                (predecessor_id,),
            )
            if canary_row is None or predecessor_row is None:
                raise KeyError("canary or predecessor is not durably recorded")
            if canary_row["scope"] != predecessor_row["scope"] or canary_row["owner"] != predecessor_row["owner"] or canary_row["owner"] != owner:
                raise ValueError("canary rollback is outside the durable owner boundary")
            canary = json.loads(canary_row["definition"])
            predecessor = json.loads(predecessor_row["definition"])
            if canary.get("lifecycle_state") != "CANARY":
                raise ValueError("only a durable CANARY record can be reverted")
            if canary.get("family_id") != predecessor.get("family_id"):
                raise ValueError("canary and predecessor do not belong to one family")
            if predecessor_id not in (canary.get("supersedes") or ()):
                raise ValueError("canary does not declare the requested predecessor")
            now = utcnow().isoformat()
            predecessor["lifecycle_state"] = "PROMOTED"
            predecessor["superseded_by"] = None
            predecessor["active_revision"] = int(predecessor.get("revision") or 1)
            history = list(predecessor.get("lifecycle_history") or ())
            history.append(
                {
                    "event": "canary_reverted",
                    "scope": predecessor.get("scope"),
                    "owner": owner,
                    "replacement": canary_id,
                    "at": now,
                }
            )
            predecessor["lifecycle_history"] = history[-100:]
            canary_history = list(canary.get("lifecycle_history") or ())
            canary_history.append(
                {
                    "event": "canary_reverted_to_predecessor",
                    "scope": canary.get("scope"),
                    "owner": owner,
                    "replacement": predecessor_id,
                    "at": now,
                }
            )
            canary["lifecycle_history"] = canary_history[-100:]
            canary["lifecycle_state"] = "SUPERSEDED"
            canary["superseded_by"] = predecessor_id
            canary["active_revision"] = None
            await db.execute_raw(
                "UPDATE generated_capabilities SET definition = ?, updated_at = ? WHERE id = ?",
                (json.dumps(predecessor, sort_keys=True), now, predecessor_id),
            )
            await db.execute_raw(
                "UPDATE generated_capabilities SET definition = ?, updated_at = ? WHERE id = ?",
                (json.dumps(canary, sort_keys=True), now, canary_id),
            )
            await db.execute_raw(
                "DELETE FROM generated_active_families WHERE scope = ? AND owner = ? AND family_id = ?",
                (
                    str(predecessor.get("scope")),
                    owner,
                    str(predecessor.get("family_id")),
                ),
            )
            await db.execute_raw(
                "INSERT INTO generated_active_families(scope, owner, family_id, capability_id, revision) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    str(predecessor.get("scope")),
                    owner,
                    str(predecessor.get("family_id")),
                    predecessor_id,
                    int(predecessor.get("revision") or 1),
                ),
            )
            return GeneratedCapability.from_record(predecessor)

    async def update_proof(
        self,
        capability_id: str,
        proof_record: dict,
    ) -> GeneratedCapability:
        """Persist updated validation/usage proof for a durable capability.

        Source and schema identity stay immutable while the operational proof
        grows with real executions.  This method deliberately updates the
        stored definition through the same ownership record; it cannot create
        a proof for an unknown or deleted capability.
        """
        await self._ensure()
        row = await self._db.fetch_one(
            "SELECT definition FROM generated_capabilities WHERE id = ? AND enabled = 1",
            (capability_id,),
        )
        if row is None:
            raise KeyError(f"unknown generated capability: {capability_id}")
        definition = json.loads(row["definition"])
        definition["proof_record"] = dict(proof_record)
        usage = dict(proof_record.get("usage") or {})
        for key, value in {
            "use_count": usage.get("uses"),
            "success_count": usage.get("successes"),
            "failure_count": usage.get("failures"),
            "quality_score": proof_record.get("quality_score"),
            "last_used_at": proof_record.get("last_used_at"),
            "lifecycle_state": proof_record.get("lifecycle_state"),
        }.items():
            if value is not None:
                definition[key] = value
        history = list(definition.get("lifecycle_history") or ())
        history.append(
            {
                "event": "proof_updated",
                "at": utcnow().isoformat(),
                "usage": usage,
                "quality_score": definition.get("quality_score", 0.0),
            }
        )
        definition["lifecycle_history"] = history[-100:]

        await self._db.execute(
            "UPDATE generated_capabilities SET definition = ?, updated_at = ? "
            "WHERE id = ? AND enabled = 1",
            (json.dumps(definition, sort_keys=True), utcnow().isoformat(), capability_id),
        )
        return GeneratedCapability.from_record(definition)

    async def get(
        self,
        capability_id: str,
        *,
        project_id: str | None = None,
        user_id: str | None = None,
        task_id: str | None = None,
    ) -> GeneratedCapability | None:
        await self._ensure()
        row = await self._db.fetch_one(
            "SELECT scope, owner, definition FROM generated_capabilities "
            "WHERE id = ? AND enabled = 1",
            (capability_id,),
        )
        if row is None:
            return None
        if row["scope"] == AffordanceScope.PROJECT.value and project_id != row["owner"]:
            return None
        if row["scope"] == AffordanceScope.USER.value and user_id != row["owner"]:
            return None
        if row["scope"] == AffordanceScope.CANDIDATE.value and task_id != row["owner"]:
            return None
        return GeneratedCapability.from_record(json.loads(row["definition"]))

    async def list(
        self,
        *,
        project_id: str | None = None,
        user_id: str | None = None,
        task_id: str | None = None,
    ) -> list[GeneratedCapability]:
        await self._ensure()
        rows = await self._db.fetch_all(
            "SELECT scope, owner, definition FROM generated_capabilities "
            "WHERE enabled = 1 ORDER BY id"
        )
        out: list[GeneratedCapability] = []
        for row in rows:
            capability = GeneratedCapability.from_record(json.loads(row["definition"]))
            if row["scope"] == AffordanceScope.PROJECT.value and row["owner"] != project_id:
                continue
            if row["scope"] == AffordanceScope.USER.value and row["owner"] != user_id:
                continue
            if row["scope"] == AffordanceScope.CANDIDATE.value and row["owner"] != task_id:
                continue
            out.append(capability)
        return out

    async def transition(
        self,
        capability_id: str,
        lifecycle_state: str,
        *,
        owner: str | None = None,
        reason: str = "",
    ) -> GeneratedCapability:
        """Persist a lifecycle transition and retain its audit history."""
        await self._ensure()
        clauses = ["id = ?"]
        params: list[str] = [capability_id]
        if owner:
            clauses.append("owner = ?")
            params.append(owner)
        row = await self._db.fetch_one(
            "SELECT definition FROM generated_capabilities WHERE " + " AND ".join(clauses),
            tuple(params),
        )
        if row is None:
            raise KeyError(f"unknown generated capability: {capability_id}")
        definition = json.loads(row["definition"])
        history = list(definition.get("lifecycle_history") or ())
        history.append(
            {
                "event": "lifecycle_transition",
                "from": definition.get("lifecycle_state", "DRAFT"),
                "to": lifecycle_state,
                "reason": reason,
                "at": utcnow().isoformat(),
            }
        )
        definition["lifecycle_state"] = lifecycle_state
        definition["lifecycle_history"] = history[-100:]
        enabled = 0 if lifecycle_state == "DEPRECATED" else 1
        await self._db.execute(
            "UPDATE generated_capabilities SET definition = ?, enabled = ?, "
            "updated_at = ? WHERE id = ?",
            (json.dumps(definition, sort_keys=True), enabled, utcnow().isoformat(), capability_id),
        )
        return GeneratedCapability.from_record(definition)

    async def find_equivalent(
        self,
        capability: GeneratedCapability,
        *,
        owner: str,
    ) -> GeneratedCapability | None:
        """Find an active same-source/schema affordance for one owner."""
        await self._ensure()
        rows = await self._db.fetch_all(
            "SELECT definition FROM generated_capabilities WHERE enabled = 1 "
            "AND scope = ? AND owner = ? ORDER BY updated_at DESC",
            (capability.scope.value, owner),
        )
        for row in rows:
            candidate = GeneratedCapability.from_record(json.loads(row["definition"]))
            if (
                candidate.code_hash == capability.code_hash
                and candidate.schema_hash == capability.schema_hash
                and candidate.declared_effects == capability.declared_effects
                and candidate.required_dependencies == capability.required_dependencies
            ):
                return candidate
        return None

    async def history(
        self,
        capability_id: str,
        *,
        owner: str | None = None,
    ) -> List[dict]:
        """Return lifecycle/proof history, including retired definitions."""
        await self._ensure()
        clauses = ["id = ?"]
        params: list[str] = [capability_id]
        if owner:
            clauses.append("owner = ?")
            params.append(owner)
        row = await self._db.fetch_one(
            "SELECT definition FROM generated_capabilities WHERE " + " AND ".join(clauses),
            tuple(params),
        )
        if row is None:
            return []
        definition = json.loads(row["definition"])
        return [dict(event) for event in definition.get("lifecycle_history") or ()]

    async def delete(self, capability_id: str) -> None:
        await self._ensure()
        await self._db.execute("DELETE FROM generated_capabilities WHERE id = ?", (capability_id,))

    async def disable(self, capability_id: str, *, owner: str | None = None) -> bool:
        """Retire a durable definition without destroying its audit record."""
        await self._ensure()
        clauses = ["id = ?", "enabled = 1"]
        params: list[str] = [capability_id]
        if owner:
            clauses.append("owner = ?")
            params.append(owner)
        row = await self._db.fetch_one(
            "SELECT definition FROM generated_capabilities WHERE " + " AND ".join(clauses),
            tuple(params),
        )
        if row is None:
            return False
        definition = json.loads(row["definition"])
        history = list(definition.get("lifecycle_history") or ())
        history.append(
            {
                "event": "lifecycle_transition",
                "from": definition.get("lifecycle_state", "ACTIVE"),
                "to": "DEPRECATED",
                "reason": "deprecated",
                "at": utcnow().isoformat(),
            }
        )
        definition["lifecycle_state"] = "DEPRECATED"
        definition["lifecycle_history"] = history[-100:]
        cursor = await self._db.execute(
            "UPDATE generated_capabilities SET enabled = 0, definition = ?, "
            "updated_at = ? WHERE " + " AND ".join(clauses),
            (json.dumps(definition, sort_keys=True), utcnow().isoformat(), *params),
        )
        return cursor.rowcount > 0

    async def garbage_collect(self, *, before: str | None = None) -> int:
        """Purge explicitly retired definitions beyond the retention boundary."""
        await self._ensure()
        if before is None:
            cursor = await self._db.execute("DELETE FROM generated_capabilities WHERE enabled = 0")
        else:
            cursor = await self._db.execute(
                "DELETE FROM generated_capabilities WHERE enabled = 0 AND updated_at < ?",
                (before,),
            )
        return int(cursor.rowcount or 0)


__all__ = ["GeneratedCapabilityStore"]
