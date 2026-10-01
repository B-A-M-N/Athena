"""Bounded reliability dimensions for model routing (audit item 16).

Historical success/cost statistics are keyed by provider, model, and role.
This module adds a bounded task-class bucket with a minimum-sample floor:
an exact (provider, model, role, task_class) bucket is authoritative only
when it has enough samples; otherwise the role-level bucket is used. This
lets Athena distinguish "model X is reliable for short code-tool tasks"
from "model X is reliable for everything" without building a learned router.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["MIN_TASK_SAMPLES", "task_class_stats"]


MIN_TASK_SAMPLES = 8


def task_class_stats(
    info: Any,
    stats: Mapping[tuple, tuple[int, int, float]],
    role: str,
    task_class: str,
) -> tuple[int, int, float]:
    """Return the authoritative (attempts, successes, latency) triple.

    Prefers the exact task-class bucket when the floor is met; falls back
    to the role-level bucket otherwise.
    """
    if task_class:
        bucket = stats.get((info.provider, info.id, role, task_class), (0, 0, 0.0))
        if bucket[0] >= MIN_TASK_SAMPLES:
            return bucket
    return stats.get((info.provider, info.id, role, ""), (0, 0, 0.0))


def stats_key(row: Mapping, metadata: Mapping, role: str) -> tuple:
    """Build the bounded reliability key for one usage row."""
    return (
        str(row.get("provider") or ""),
        str(row.get("model") or ""),
        role,
        str(metadata.get("task_class") or ""),
    )
