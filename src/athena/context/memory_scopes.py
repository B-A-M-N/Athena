"""Memory scope selection, weighting, and the configured outage fallback.

Split out of :mod:`athena.context.retrieval` at a real ownership boundary:
retrieval assembles context; this module decides which memory scopes a turn
may see and in what order.

Two behaviors are load-bearing:

* **Scope weighting (P1-12).** The current session outranks the project,
  which outranks user memory, which outranks global.  Weighting applies during
  ranking; the per-scope list bounds how much each scope may contribute.
  ``TASK`` is always searched — dropping it would silently lose the task's own
  memory whenever the combined path was unavailable.
* **The outage fallback is explicit.** A semantic-retrieval outage falls back
  to lexical relevance only when the operator configured
  ``memory_retrieval_fallback = "relevance"``; the default (``none``) returns
  nothing rather than silently downgrading the search strategy.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from athena.context.scoring import (
    MEMORY_SCOPE_WEIGHTS,
    strong_matches,
)
from athena.protocol.memory import MemoryScope
from athena.protocol.tasks import TaskSpec

__all__ = [
    "COMBINED_LIMIT",
    "MEMORY_CACHE_MAX",
    "MEMORY_SCOPE_WEIGHTS",
    "search_each_scope",
    "job_lineage_id",
    "lexical_scopes",
    "memory_scopes",
    "strong_matches",
]

#: Bound on records requested from a combined scope retrieval.
COMBINED_LIMIT = 24

#: Bound on cached per-task memory retrievals, evicted oldest-first.
MEMORY_CACHE_MAX = 256


def job_lineage_id(task: TaskSpec) -> str | None:
    """The scheduled-job lineage id for this task, when it has one."""
    lineage = (task.metadata or {}).get("_schedule_lineage")
    if (
        isinstance(lineage, Mapping)
        and lineage.get("continuity") == "job_memory"
        and lineage.get("job_id")
    ):
        return str(lineage["job_id"])
    return None


def memory_scopes(task: TaskSpec, *, principal_id: str) -> list[tuple[MemoryScope, str | None]]:
    """Scopes in descending precedence for one task.

    Session first (most specific), then TASK, then the scheduled job, then
    project, user, and finally global.
    """
    scopes: list[tuple[MemoryScope, str | None]] = []
    if task.session_id:
        scopes.append((MemoryScope.SESSION, task.session_id))
    scopes.append((MemoryScope.TASK, task.id))
    job_id = job_lineage_id(task)
    if job_id:
        scopes.append((MemoryScope.JOB, job_id))
    scopes.append((MemoryScope.PROJECT, task.workspace.id if task.workspace else None))
    scopes.append((MemoryScope.USER, principal_id))
    scopes.append((MemoryScope.GLOBAL, None))
    return scopes


def lexical_scopes(task: TaskSpec, *, principal_id: str) -> list[tuple[MemoryScope, str | None]]:
    """Scopes searched by the explicit lexical fallback.

    Identical precedence to :func:`memory_scopes`; the difference is the
    retrieval strategy, not which memories are eligible.
    """
    return memory_scopes(task, principal_id=principal_id)


async def search_each_scope(
    store: Any,
    task: TaskSpec,
    scopes: Sequence[tuple[MemoryScope, str | None]],
    *,
    on_error,
) -> list[Any]:
    """Search each scope independently, recording per-scope degradation.

    One failing scope must not discard the memories already retrieved from the
    scopes that succeeded.
    """
    out: list[Any] = []
    for scope, scope_id in scopes:
        try:
            out.extend(await store.search(task.objective, scope=scope, scope_id=scope_id))
        except Exception as exc:
            on_error(exc, scope)
    return out
