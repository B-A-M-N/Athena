"""Durable provider-usage row mechanics and reliability aggregation.

Split out of :mod:`athena.state.provider_usage` at the row boundary: the
store remains the usage authority facade, while this module owns the attempt/
completion row writes, the row read projections, and the per-route
reliability aggregation the model router consumes.

The aggregation window is applied *per route* so one busy provider cannot
crowd another admitted candidate out of its own reliability window.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from athena.protocol.ids import new_id
from athena.protocol.messages import utcnow

__all__ = [
    "aggregate_reliability",
    "decode_usage_row",
    "list_recent_usage",
    "list_task_usage",
    "record_attempt",
    "record_completion",
]

#: Upper bound on the per-route row window, so a wide candidate set cannot
#: turn one aggregation into an unbounded scan.
MAX_ROUTE_WINDOW = 100_000

_PRIMARY_ROLE = "primary"


async def aggregate_reliability(
    db: Any,
    *,
    candidates: Sequence[tuple[str, str]],
    roles: Sequence[str] | None = None,
    since: str | None = None,
    limit: int = 5000,
) -> dict[tuple[str, str, str, str], tuple[int, int, float]]:
    """Aggregate attempts/successes/latency per (provider, model, role, class).

    The store owns the aggregation window and grouping so one busy provider
    cannot crowd another admitted candidate out of a latest-N result.  State
    and duration remain provider accounting metadata projected here.
    """
    if not candidates:
        return {}
    match = _RouteFilter.from_candidates(candidates, roles=roles, since=since)
    window = max(1, min(int(limit), MAX_ROUTE_WINDOW))
    rows = await db.fetch_all(match.sql(window), match.params_with_window(window))
    aggregates: dict[tuple[str, str, str, str], tuple[int, int, float]] = {}
    for row in rows:
        key = (
            str(row.get("provider") or ""),
            str(row.get("model") or ""),
            str(row.get("role") or _PRIMARY_ROLE),
            str(row.get("task_class") or ""),
        )
        measured, success = _row_outcome(row)
        if measured is None:
            continue
        attempts, successes, latency = aggregates.get(key, (0, 0, 0.0))
        aggregates[key] = (attempts + 1, successes + success, latency + measured)
    return aggregates


async def record_attempt(
    db: Any,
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
    """Insert one provider/model attempt row, including failed attempts."""
    uid = usage_id or new_id("usage")
    await db.execute(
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
            utcnow().isoformat(),
            json.dumps(dict(metadata or {})),
        ),
    )
    return uid


async def record_completion(
    db: Any,
    usage_id: str,
    *,
    input_tokens: int,
    output_tokens: int,
    cost_usd: str | None = None,
    metadata: dict | None = None,
) -> bool:
    """Complete one attempt exactly once; never rewrite a completed row."""
    now = utcnow().isoformat()
    if metadata is None:
        cursor = await db.execute(
            "UPDATE provider_usage SET input_tokens = ?, output_tokens = ?, "
            "cost_usd = ?, ended_at = ? WHERE id = ? AND ended_at IS NULL",
            (input_tokens, output_tokens, cost_usd, now, usage_id),
        )
        return cursor.rowcount == 1
    cursor = await db.execute(
        "UPDATE provider_usage SET input_tokens = ?, output_tokens = ?, "
        "cost_usd = ?, ended_at = ?, metadata = ? WHERE id = ? AND ended_at IS NULL",
        (input_tokens, output_tokens, cost_usd, now, json.dumps(dict(metadata)), usage_id),
    )
    return cursor.rowcount == 1


async def list_task_usage(db: Any, task_id: str) -> list[dict]:
    """Every usage row recorded for one task, oldest first."""
    rows = await db.fetch_all(
        "SELECT * FROM provider_usage WHERE task_id = ? ORDER BY started_at ASC",
        (task_id,),
    )
    return [decode_usage_row(row) for row in rows]


async def list_recent_usage(db: Any, limit: int = 100) -> list[dict]:
    """The most recent usage rows across all tasks."""
    rows = await db.fetch_all(
        "SELECT * FROM provider_usage ORDER BY started_at DESC LIMIT ?",
        (limit,),
    )
    return [decode_usage_row(row) for row in rows]


class _RouteFilter:
    """The candidate/role/horizon predicate for one aggregation."""

    __slots__ = ("clauses", "params")

    def __init__(self, clauses: list[str], params: list[Any]) -> None:
        self.clauses = clauses
        self.params = params

    @classmethod
    def from_candidates(
        cls,
        candidates: Sequence[tuple[str, str]],
        *,
        roles: Sequence[str] | None,
        since: str | None,
    ) -> "_RouteFilter":
        clauses: list[str] = []
        params: list[Any] = []
        grouped: dict[str, list[str]] = {}
        for provider, model in candidates:
            grouped.setdefault(str(provider), []).append(str(model))
        for provider, models in sorted(grouped.items()):
            placeholders = ",".join("?" for _ in models)
            clauses.append(f"(provider = ? AND model IN ({placeholders}))")
            params.extend((provider, *models))
        role_values = sorted({str(role) for role in (roles or ()) if str(role)})
        if role_values:
            # JSON1 extraction also matches legacy rows whose metadata JSON is
            # unavailable by treating them as the primary role.
            placeholders = ",".join("?" for _ in role_values)
            clauses.append(
                f"COALESCE(json_extract(metadata, '$.role'), '{_PRIMARY_ROLE}') IN ({placeholders})"
            )
            params.extend(role_values)
        if since:
            clauses.append("started_at >= ?")
            params.append(since)
        return cls(clauses, params)

    def sql(self, window: int) -> str:
        where = ("WHERE " + " AND ".join(self.clauses)) if self.clauses else ""
        # Window the latest N rows *per route* so one busy provider cannot
        # crowd another admitted candidate out of its own window.
        return (
            "SELECT provider, model, role, task_class, metadata FROM ("
            " SELECT provider, model,"
            f" COALESCE(json_extract(metadata, '$.role'), '{_PRIMARY_ROLE}') AS role,"
            " COALESCE(json_extract(metadata, '$.task_class'), '') AS task_class,"
            " metadata, ROW_NUMBER() OVER ("
            f"  PARTITION BY provider, model,"
            f"  COALESCE(json_extract(metadata, '$.role'), '{_PRIMARY_ROLE}')"
            "  ORDER BY started_at DESC"
            " ) AS rn"
            " FROM provider_usage"
            f" {where}"
            ") WHERE rn <= ?"
        )

    def params_with_window(self, window: int) -> tuple[Any, ...]:
        return (*self.params, window)


def decode_usage_row(row: dict) -> dict:
    """Decode one usage row's metadata envelope in place."""
    val = row.get("metadata")
    if val:
        try:
            row["metadata"] = json.loads(val)
        except (TypeError, ValueError):
            pass
    return row


def decode_metadata(value: Any) -> Mapping[str, Any] | None:
    """Decode a metadata envelope without mutating the source row."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return None
    return value if isinstance(value, Mapping) else None


def _row_outcome(row: Mapping[str, Any]) -> tuple[float | None, int]:
    """Return (measured latency, success flag) or (None, 0) when unusable."""
    raw = decode_metadata(row.get("metadata"))
    if raw is None:
        return None, 0
    state = str(raw.get("state") or "").lower()
    if state not in {"success", "failed"}:
        return None, 0
    duration = raw.get("duration_ms")
    try:
        measured = max(0.0, float(duration) if duration is not None else 0.0)
    except (TypeError, ValueError):
        measured = 0.0
    return measured, int(state == "success")
