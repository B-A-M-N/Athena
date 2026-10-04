"""Memory scope precedence and the configured outage fallback.

Extracted from `ContextRetrieval._load_memories` into
`athena.context.memory_scopes`.  The contracts pinned here:

* ``TASK`` is always searched.  Dropping it silently loses the task's own
  memory — this was the defect behind handoff item 2.
* Precedence runs session -> task -> job -> project -> user -> global.
* A per-scope failure must not discard memories already retrieved.
"""

from __future__ import annotations

import pytest

from athena.context.memory_scopes import (
    COMBINED_LIMIT,
    job_lineage_id,
    lexical_scopes,
    memory_scopes,
    search_each_scope,
)
from athena.protocol.memory import MemoryScope
from athena.protocol.tasks import TaskSpec


def _task(**overrides) -> TaskSpec:
    base = {"id": "task-1", "objective": "fix the failing import"}
    base.update(overrides)
    return TaskSpec(**base)


class TestScopePrecedence:
    def test_task_scope_is_always_present(self):
        """Regression: TASK was dropped from the fallback scope list."""
        scopes = memory_scopes(_task(), principal_id="alice")
        assert (MemoryScope.TASK, "task-1") in scopes

    def test_precedence_order(self):
        scopes = memory_scopes(
            _task(
                session_id="sess-1",
                metadata={"_schedule_lineage": {"continuity": "job_memory", "job_id": "job-9"}},
            ),
            principal_id="alice",
        )
        order = [scope for scope, _ in scopes]
        assert order == [
            MemoryScope.SESSION,
            MemoryScope.TASK,
            MemoryScope.JOB,
            MemoryScope.PROJECT,
            MemoryScope.USER,
            MemoryScope.GLOBAL,
        ]

    def test_session_omitted_when_absent(self):
        scopes = memory_scopes(_task(), principal_id="alice")
        assert MemoryScope.SESSION not in [scope for scope, _ in scopes]

    def test_job_scope_requires_matching_continuity(self):
        assert job_lineage_id(_task(metadata={"_schedule_lineage": {"job_id": "job-9"}})) is None
        assert (
            job_lineage_id(
                _task(
                    metadata={"_schedule_lineage": {"continuity": "job_memory", "job_id": "job-9"}}
                )
            )
            == "job-9"
        )

    def test_lexical_fallback_uses_the_same_eligible_scopes(self):
        task = _task(session_id="sess-1")
        assert lexical_scopes(task, principal_id="alice") == memory_scopes(
            task, principal_id="alice"
        )

    def test_combined_limit_is_bounded(self):
        assert COMBINED_LIMIT > 0


class _Store:
    def __init__(self, failing_scope=None):
        self.failing_scope = failing_scope
        self.searched: list[MemoryScope] = []

    async def search(self, objective, *, scope, scope_id=None, **_kwargs):
        self.searched.append(scope)
        if scope is self.failing_scope:
            raise RuntimeError("scope unavailable")
        return [{"content": f"memory from {scope.value}"}]


class TestSearchEachScope:
    async def test_one_failing_scope_does_not_discard_the_rest(self):
        store = _Store(failing_scope=MemoryScope.PROJECT)
        errors: list[tuple] = []
        out = await search_each_scope(
            store,
            _task(),
            [
                (MemoryScope.SESSION, "sess-1"),
                (MemoryScope.TASK, "task-1"),
                (MemoryScope.PROJECT, "repo"),
                (MemoryScope.GLOBAL, None),
            ],
            on_error=lambda exc, scope: errors.append((scope, exc)),
        )
        assert len(out) == 3
        assert [scope for scope, _ in errors] == [MemoryScope.PROJECT]
        assert store.searched == [
            MemoryScope.SESSION,
            MemoryScope.TASK,
            MemoryScope.PROJECT,
            MemoryScope.GLOBAL,
        ]

    async def test_all_scopes_searched_on_success(self):
        store = _Store()
        out = await search_each_scope(
            store,
            _task(),
            [(MemoryScope.TASK, "task-1"), (MemoryScope.GLOBAL, None)],
            on_error=lambda exc, scope: pytest.fail("unexpected degradation"),
        )
        assert len(out) == 2
