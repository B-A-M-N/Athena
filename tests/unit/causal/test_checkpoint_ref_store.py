"""Durable checkpoint-ref ownership and restart reconciliation (item 3)."""

from __future__ import annotations

import pytest

from athena.causal.checkpoint import CheckpointManager
from athena.causal.ref_store import CheckpointRefStore
from athena.state.database import Database


@pytest.fixture
async def db():
    database = Database(":memory:")
    await database._ensure_ready()
    yield database
    await database.close()


async def test_retain_and_release_through_durable_store(db):
    store = CheckpointRefStore(db)
    manager = CheckpointManager(str("/tmp/test_ckpt_refs"), ref_store=store)
    # Simulate a captured checkpoint by registering a ref record directly.
    refs = {"ckpt_1": {"refcount": 1, "owners": ["task_1"], "terminal_state": None}}
    await manager.persist_refs_durable(refs)
    # Retain adds a second owner.
    refs["ckpt_1"]["refcount"] = 2
    refs["ckpt_1"]["owners"] = ["task_1", "task_2"]
    await manager.persist_refs_durable(refs)
    loaded = await manager.load_refs_durable()
    assert loaded["ckpt_1"]["refcount"] == 2
    # Release one owner.
    refs["ckpt_1"]["refcount"] = 1
    refs["ckpt_1"]["owners"] = ["task_2"]
    await manager.persist_refs_durable(refs)
    loaded = await manager.load_refs_durable()
    assert loaded["ckpt_1"]["refcount"] == 1


async def test_terminal_state_is_durable(db):
    store = CheckpointRefStore(db)
    manager = CheckpointManager(str("/tmp/test_ckpt_refs"), ref_store=store)
    refs = {"ckpt_2": {"refcount": 0, "owners": [], "terminal_state": "RELEASED"}}
    await manager.persist_refs_durable(refs)
    loaded = await store.load()
    assert loaded["ckpt_2"]["terminal_state"] == "RELEASED"


async def test_delete_removes_durable_ref(db):
    store = CheckpointRefStore(db)
    manager = CheckpointManager(str("/tmp/test_ckpt_refs"), ref_store=store)
    refs = {"ckpt_3": {"refcount": 0, "owners": [], "terminal_state": "RELEASED"}}
    await manager.persist_refs_durable(refs)
    await manager.delete_ref_durable("ckpt_3")
    loaded = await store.load()
    assert "ckpt_3" not in loaded


async def test_restart_loads_refs_from_durable_store(db):
    """A new CheckpointManager instance reads the same durable records."""
    store = CheckpointRefStore(db)
    first = CheckpointManager(str("/tmp/test_ckpt_refs"), ref_store=store)
    refs = {"ckpt_4": {"refcount": 1, "owners": ["task_1"], "terminal_state": None}}
    await first.persist_refs_durable(refs)
    # Simulate a process restart: a new manager over the same store.
    second = CheckpointManager(str("/tmp/test_ckpt_refs"), ref_store=store)
    loaded = await second.load_refs_durable()
    assert loaded["ckpt_4"]["refcount"] == 1
    assert loaded["ckpt_4"]["owners"] == ["task_1"]
