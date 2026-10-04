from __future__ import annotations

from collections.abc import Sequence

from athena.state.database import Database
from athena.state.provider_usage_rows import (
    aggregate_reliability,
    list_recent_usage,
    list_task_usage,
    record_attempt,
    record_completion,
)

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
        return await record_attempt(
            self._db,
            provider=provider,
            model=model,
            task_id=task_id,
            session_id=session_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            metadata=metadata,
            usage_id=usage_id,
        )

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
        return await record_completion(
            self._db,
            usage_id,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            cost_usd=cost_usd,
            metadata=metadata,
        )

    async def list_for_task(self, task_id: str) -> list[dict]:
        return await list_task_usage(self._db, task_id)

    async def aggregate_reliability(
        self,
        *,
        candidates: Sequence[tuple[str, str]],
        roles: Sequence[str] | None = None,
        since: str | None = None,
        limit: int = 5000,
    ) -> dict[tuple[str, str, str, str], tuple[int, int, float]]:
        """Aggregate per candidate/route directly from durable usage rows.

        The window and grouping are owned by
        :mod:`athena.state.provider_reliability` so one busy provider cannot
        crowd another admitted candidate out of a latest-N result.  The key is
        (provider, model, role, task_class); state and duration remain
        provider accounting metadata at that boundary.
        """
        return await aggregate_reliability(
            self._db,
            candidates=candidates,
            roles=roles,
            since=since,
            limit=limit,
        )

    async def list_recent(self, limit: int = 100) -> list[dict]:
        return await list_recent_usage(self._db, limit)
