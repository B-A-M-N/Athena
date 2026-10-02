from __future__ import annotations

import json
from collections.abc import Mapping, Sequence

from athena.protocol.ids import new_id
from athena.protocol.messages import utcnow
from athena.state.database import Database

__all__ = ["ProviderUsageStore"]


class ProviderUsageStore:
    """Records provider/model request history for durable querying.

    Each model attempt (including failed/fallback attempts) is recorded so
    provider usage, tokens, and costs are durably queryable.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    async def record_attempt(
        self,
        *,
        provider: str,
        model: str,
        task_id: str | None = None,
        session_id: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        cost_usd: str | None = None,
        metadata: dict | None = None,
        usage_id: str | None = None,
    ) -> str:
        """Record a model attempt (successful or failed)."""
        uid = usage_id or new_id("usage")
        now = utcnow().isoformat()
        await self._db.execute(
            "INSERT INTO provider_usage("
            "id, provider, model, task_id, session_id, input_tokens, "
            "output_tokens, cost_usd, started_at, metadata"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO NOTHING",
            (
                uid,
                provider,
                model,
                task_id,
                session_id,
                input_tokens,
                output_tokens,
                cost_usd,
                now,
                json.dumps(dict(metadata or {})),
            ),
        )
        return uid

    async def record_completion(
        self,
        usage_id: str,
        *,
        input_tokens: int,
        output_tokens: int,
        cost_usd: str | None = None,
        metadata: dict | None = None,
    ) -> bool:
        """Complete one attempt without rewriting an already completed row."""
        now = utcnow().isoformat()
        if metadata is None:
            cursor = await self._db.execute(
                "UPDATE provider_usage SET input_tokens = ?, output_tokens = ?, "
                "cost_usd = ?, ended_at = ? WHERE id = ? AND ended_at IS NULL",
                (input_tokens, output_tokens, cost_usd, now, usage_id),
            )
            return cursor.rowcount == 1
        cursor = await self._db.execute(
            "UPDATE provider_usage SET input_tokens = ?, output_tokens = ?, "
            "cost_usd = ?, ended_at = ?, metadata = ? WHERE id = ? AND ended_at IS NULL",
            (input_tokens, output_tokens, cost_usd, now, json.dumps(dict(metadata)), usage_id),
        )
        return cursor.rowcount == 1

    async def list_for_task(self, task_id: str) -> list[dict]:
        rows = await self._db.fetch_all(
            "SELECT * FROM provider_usage WHERE task_id = ? ORDER BY started_at ASC",
            (task_id,),
        )
        return [_decode(r) for r in rows]

    async def aggregate_reliability(
        self,
        *,
        candidates: Sequence[tuple[str, str]],
        roles: Sequence[str] | None = None,
        since: str | None = None,
        limit: int = 5000,
    ) -> dict[tuple[str, str, str, str], tuple[int, int, float]]:
        """Aggregate per candidate/route directly from durable usage rows.

        The store owns the aggregation window and grouping so one busy
        provider cannot crowd another admitted candidate out of a latest-N
        result.  The key is (provider, model, role, task_class); state and
        duration remain provider accounting metadata until this boundary.
        """
        if not candidates:
            return {}
        clauses: list[str] = []
        params: list[object] = []
        grouped_candidates: dict[str, list[str]] = {}
        for provider, model in candidates:
            grouped_candidates.setdefault(str(provider), []).append(str(model))
        for provider, models in sorted(grouped_candidates.items()):
            placeholders = ",".join("?" for _ in models)
            clauses.append(f"(provider = ? AND model IN ({placeholders}))")
            params.extend((provider, *models))
        role_values = sorted({str(role) for role in (roles or ()) if str(role)})
        if role_values:
            # JSON1 extraction also matches legacy rows whose metadata JSON
            # is unavailable by treating them as the primary role.
            placeholders = ",".join("?" for _ in role_values)
            clauses.append(
                f"COALESCE(json_extract(metadata, '$.role'), 'primary') IN ({placeholders})"
            )
            params.extend(role_values)
        if since:
            clauses.append("started_at >= ?")
            params.append(since)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = await self._db.fetch_all(
            "SELECT provider, model,"
            " COALESCE(json_extract(metadata, '$.role'), 'primary') AS role,"
            " COALESCE(json_extract(metadata, '$.task_class'), '') AS task_class,"
            " metadata"
            " FROM provider_usage"
            f" {where} ORDER BY started_at DESC LIMIT ?",
            (*params, max(1, min(int(limit), 100_000))),
        )
        aggregates: dict[tuple[str, str, str, str], tuple[int, int, float]] = {}
        for row in rows:
            metadata = row.get("metadata")
            if isinstance(metadata, str):
                try:
                    metadata = json.loads(metadata)
                except (TypeError, ValueError):
                    metadata = {}
            if not isinstance(metadata, Mapping):
                continue
            state = str(metadata.get("state") or "").lower()
            if state not in {"success", "failed"}:
                continue
            duration = metadata.get("duration_ms")
            try:
                measured = max(0.0, float(duration) if duration is not None else 0.0)
            except (TypeError, ValueError):
                measured = 0.0
            key = (
                str(row.get("provider") or ""),
                str(row.get("model") or ""),
                str(row.get("role") or "primary"),
                str(row.get("task_class") or ""),
            )
            attempts, successes, latency = aggregates.get(key, (0, 0, 0.0))
            aggregates[key] = (
                attempts + 1,
                successes + int(state == "success"),
                latency + measured,
            )
        return aggregates

    async def list_recent(self, limit: int = 100) -> list[dict]:
        rows = await self._db.fetch_all(
            "SELECT * FROM provider_usage ORDER BY started_at DESC LIMIT ?",
            (limit,),
        )
        return [_decode(r) for r in rows]


def _decode(row: dict) -> dict:
    val = row.get("metadata")
    if val:
        try:
            row["metadata"] = json.loads(val)
        except (TypeError, ValueError):
            pass
    return row
