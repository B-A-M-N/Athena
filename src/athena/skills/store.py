"""Read/refresh facade over the durable skill lifecycle.

Split out of :mod:`athena.skills.lifecycle` at a real ownership boundary:
`SkillLifecycle` owns durable state transitions; this facade is what the
capability wrapper and the context compiler actually call.

It prefers a persistent lifecycle and falls back to a loader for read-only
search, so a caller never has to know which one is configured.

Refreshing is deliberately a separate, explicit operation: the loader owns
parsing and unchanged-version conflict detection, and this facade only
reconciles *new* name/version pairs into durable state.  A changed body under
an unchanged version stays report-only rather than silently replacing content
of an apparently stable revision.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.skills.models import Skill

__all__ = ["SkillStore"]


class SkillStore:
    """Facade for the :class:`~athena.capabilities.skills.SkillsCapability`
    wrapper and the context compiler (``search`` / ``trigger`` / ``load_active``).
    Prefers a persistent :class:`SkillLifecycle`; falls back to a loader for
    read-only search.
    """

    def __init__(self, loader=None, lifecycle=None) -> None:
        self._loader = loader
        self._lifecycle = lifecycle

    async def search(self, query: str = "", *, limit: int = 10) -> list[Skill]:
        if self._lifecycle is not None:
            return await self._lifecycle.search(query=query, limit=limit)
        loaded = await self._loader.load() if self._loader else []
        if not query:
            return loaded[:limit]
        q = query.lower()
        return [s for s in loaded if q in f"{s.name} {s.description} {s.body}".lower()][:limit]

    async def trigger(
        self, skill_id: str, arguments: Mapping[str, Any], *, task_id: str | None = None
    ) -> Skill:
        if self._lifecycle is not None:
            return await self._lifecycle.trigger(skill_id, arguments, task_id=task_id)
        raise KeyError(f"no such skill: {skill_id}")

    async def record_selection_evidence(
        self, records: list[dict[str, Any]], *, task_id: str
    ) -> int:
        if self._lifecycle is not None:
            return await self._lifecycle.record_selection_evidence(records, task_id=task_id)
        return 0

    async def record_outcome(self, skill_id: str, **kwargs: Any) -> dict[str, Any]:
        if self._lifecycle is not None:
            return await self._lifecycle.record_outcome(skill_id, **kwargs)
        return {"status": "unavailable", "skill_id": skill_id}

    async def load_active(self) -> list[Skill]:
        if self._lifecycle is not None:
            return await self._lifecycle.list(active_only=True)
        return await self._loader.load_active() if self._loader else []

    async def refresh_file_backed(self) -> dict[str, Any]:
        """Refresh file-backed skills without mutating the current turn.

        The loader owns parsing and conflict detection. This facade only
        reconciles newly discovered name/version pairs into the durable
        lifecycle; unchanged-version content conflicts remain report-only.
        """
        if self._loader is None:
            return {"status": "unavailable", "refreshed": 0, "installed": 0, "conflicts": []}
        refreshed, conflicts = self._loader.refresh()
        installed = 0
        if self._lifecycle is not None:
            existing = await self._lifecycle.list()
            known = {(skill.name, skill.version) for skill in existing}
            for skill in refreshed:
                key = (skill.name, skill.version)
                if key in known:
                    continue
                if any(
                    conflict.get("name") == skill.name and conflict.get("version") == skill.version
                    for conflict in conflicts
                ):
                    continue
                await self._lifecycle.install(skill)
                known.add(key)
                installed += 1
        result = {
            "status": "conflicts" if conflicts else "refreshed",
            "refreshed": len(refreshed),
            "installed": installed,
            "conflicts": conflicts,
        }
        if self._lifecycle is not None and self._lifecycle._refresh_event_sink is not None:
            await self._lifecycle._refresh_event_sink(result)
        return result
