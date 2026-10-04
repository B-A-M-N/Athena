"""Explicit semantic-memory outage fallback policy."""

from __future__ import annotations

import pytest

from athena.context.compiler import ContextCompiler
from athena.context.retrieval import ContextRetrieval
from athena.protocol.memory import MemoryScope
from athena.protocol.tasks import TaskSpec


class _UnavailableStore:
    """Combined retrieval fails; lexical search records the authority used."""

    def __init__(self) -> None:
        self.searched: list[MemoryScope] = []

    async def search_scopes(self, *_args, **_kwargs):
        raise RuntimeError("semantic memory unavailable")

    async def search(self, _query, *, scope, _scope_id=None, **_kwargs):
        self.searched.append(scope)
        return [{"content": "fix the failing import", "summary": ""}]


class _NoFallbackStore(_UnavailableStore):
    async def search(self, *_args, **_kwargs):
        raise AssertionError("lexical fallback must be disabled by default")


@pytest.fixture
def task() -> TaskSpec:
    return TaskSpec(id="task-memory", objective="fix the failing import", workspace=None)


async def test_default_semantic_outage_has_no_silent_lexical_fallback(task):
    compiler = ContextCompiler(memory_store=_NoFallbackStore())
    assert await ContextRetrieval(compiler)._load_memories(task) == []


async def test_configured_relevance_fallback_preserves_task_scope(task):
    store = _UnavailableStore()
    compiler = ContextCompiler(memory_store=store, memory_retrieval_fallback="relevance")
    out = await ContextRetrieval(compiler)._load_memories(task)
    assert MemoryScope.TASK in store.searched
    assert MemoryScope.SESSION not in store.searched
    assert out


def test_invalid_fallback_policy_is_rejected():
    with pytest.raises(Exception, match="memory_retrieval_fallback"):
        ContextCompiler(memory_retrieval_fallback="lexical")
