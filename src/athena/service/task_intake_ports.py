"""Explicit service boundary for canonical task admission assembly."""

from __future__ import annotations

from typing import Any

__all__ = ["TaskIntakePorts"]


class TaskIntakePorts:
    """Expose only configuration and service admission operations."""

    _RESOURCES = {
        "default_workspace": "_default_workspace",
        "config": "config",
        "task_manager": "_task_manager",
        "mutation_store": "_store_mutations",
        "external_effect_store": "_external_effect_store",
    }
    _OPERATIONS = {
        "validate_request_metadata": "_validate_request_metadata",
        "normalize_acceptance": "_normalize_agent_request_acceptance",
    }

    def __init__(self, owner: Any) -> None:
        self._owner = owner

    async def committed_effects(self, task_id: str) -> bool:
        """Return whether durable mutation/external history proves any committed effect."""
        mutation_store = self.mutation_store
        external_store = self.external_effect_store
        if mutation_store is not None:
            receipts = await mutation_store.list_for_task(task_id)
            if any(str(row.get("status") or "") == "COMPLETED" for row in receipts):
                return True
        if external_store is not None:
            # The bounded receipt list is intentional: this is a per-task
            # admission query, not a bulk history scan.
            rows = await external_store._list_unlocked()
            if any(
                str(row.get("task_id") or "") == task_id
                and str(row.get("status") or "") == "COMPLETED"
                for row in rows
            ):
                return True
        return False

    def __getattr__(self, name: str) -> Any:
        target = self._RESOURCES.get(name) or self._OPERATIONS.get(name)
        if target is None:
            raise AttributeError(f"task intake port is not allowed: {name}")
        return getattr(self._owner, target)
