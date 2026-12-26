from __future__ import annotations

import pytest

from athena.protocol.admission_identity import (
    TaskIdentityConflict,
    admission_fingerprint,
    admission_fingerprint_v1,
)
from athena.protocol.errors import ModelProviderUnconfigured
from athena.protocol.tasks import Durability, TaskSpec
from athena.state.database import Database
from athena.state.events import EventStore
from athena.state.sessions import SessionRepository
from athena.state.tasks import TaskStore
from athena.tasks.manager import TaskManager


class _BoomBudget:
    """Budget tracker whose registration intentionally fails."""

    def __init__(self):
        self.calls = 0

    def register(self, spec) -> None:
        self.calls += 1
        raise RuntimeError("ledger backend down")


class _BoomCancellations:
    def __init__(self):
        self.calls = 0

    def reset(self, task_id) -> None:
        self.calls += 1
        raise RuntimeError("reset backend down")


class _BoomEvents:
    """Event store whose append_event intentionally fails."""

    def __init__(self):
        self.emitted = 0

    async def append_event(self, *args, **kwargs):
        self.emitted += 1
        raise RuntimeError("event bus down")


@pytest.mark.asyncio
async def test_authority_commits_before_bookkeeping_and_bookkeeping_failure_is_nonfatal() -> None:
    """Durability split (task #11): the durable task row is the authority and
    must commit BEFORE any bookkeeping. A failing budget/cancellation
    registration or event emit must NOT surface as a failed ``create`` for a
    task that was actually admitted, and the row must remain durably present."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        sessions = SessionRepository(db)
        tasks = TaskStore(db)
        budgets = _BoomBudget()
        cancellations = _BoomCancellations()
        events = _BoomEvents()

        manager = TaskManager(
            task_store=tasks,
            events=events,
            sessions=sessions,
            budgets=budgets,
            cancellations=cancellations,
        )
        spec = TaskSpec(id="durable-task", objective="must persist", session_id="new-session")

        # create does NOT raise even though every bookkeeping sink fails.
        created = await manager.create(spec)

        assert created.id == spec.id
        # The authority row is durably present regardless of bookkeeping loss.
        assert await tasks.get("durable-task") is not None
        assert await sessions.get("new-session") is not None
        # The bookkeeping was attempted; its failures were logged, not raised.
        assert budgets.calls == 1
        assert events.emitted == 1
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_task_manager_admits_before_creating_session_or_task() -> None:
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        sessions = SessionRepository(db)
        tasks = TaskStore(db)
        admitted = []

        async def reject(spec) -> None:
            admitted.append(spec.id)
            raise ModelProviderUnconfigured("provider unavailable")

        manager = TaskManager(
            task_store=tasks,
            events=EventStore(db),
            sessions=sessions,
            readiness_guard=reject,
        )
        spec = TaskSpec(id="admission-task", objective="must not persist", session_id="new-session")

        with pytest.raises(ModelProviderUnconfigured):
            await manager.create(spec)

        assert admitted == ["admission-task"]
        assert await sessions.get("new-session") is None
        assert await tasks.get("admission-task") is None
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_bookkeeping_helper_enforces_durability_split() -> None:
    """P1-27: the split is classified, not just commented.

    A BOOKKEEPING-classified write failing after the authority commit is
    logged and swallowed; an AUTHORITY-classified write routed through the
    deferred path re-raises, so the contract cannot silently erode.
    """
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        manager = TaskManager(task_store=TaskStore(db), events=EventStore(db))

        async def boom() -> None:
            raise RuntimeError("sink down")

        # BOOKKEEPING: failure is non-fatal.
        await manager._bookkeeping("t1", Durability.BOOKKEEPING, "ledger flush", boom)
        # AUTHORITY: failure propagates — the operation did not happen.
        with pytest.raises(RuntimeError, match="sink down"):
            await manager._bookkeeping("t1", Durability.AUTHORITY, "status transition", boom)
    finally:
        await db.close()

@pytest.mark.asyncio
async def test_same_task_id_authority_metadata_change_is_rejected() -> None:
    """F1 boundary: resolved autonomy is admission identity, not mutable metadata."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        await manager.create(
            TaskSpec(
                id="authority-collision",
                objective="same work",
                metadata={"autonomy": "supervised", "status": "RUNNING"},
            )
        )
        with pytest.raises(TaskIdentityConflict):
            await manager.create(
                TaskSpec(
                    id="authority-collision",
                    objective="same work",
                    metadata={"autonomy": "autonomous", "status": "RUNNING"},
                )
            )
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_same_task_id_runtime_bookkeeping_remains_idempotent() -> None:
    """F1 positive control: lifecycle bookkeeping cannot fork admission identity."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        first = await manager.create(
            TaskSpec(
                id="runtime-bookkeeping",
                objective="same work",
                metadata={"autonomy": "supervised", "status": "RUNNING"},
            )
        )
        second = await manager.create(
            TaskSpec(
                id="runtime-bookkeeping",
                objective="same work",
                metadata={"autonomy": "supervised", "status": "COMPLETE", "recovery_required": True},
            )
        )
        assert second.id == first.id
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_legacy_row_without_fingerprint_rejects_authority_change() -> None:
    """Legacy rows without a durable fingerprint must not silently rewrite identity."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        await tasks.insert_task(
            "legacy-row",
            None,
            None,
            "same work",
            admission_fingerprint=None,
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        await manager.create(
            TaskSpec(
                id="legacy-row",
                objective="same work",
                metadata={"autonomy": "supervised", "status": "RUNNING"},
            )
        )
        with pytest.raises(TaskIdentityConflict):
            await manager.create(
                TaskSpec(
                    id="legacy-row",
                    objective="same work",
                    metadata={"autonomy": "autonomous", "status": "RUNNING"},
                )
            )
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_corrupted_v2_fingerprint_is_rejected() -> None:
    """A corrupted v2 fingerprint must not be rescued by a matching decoded spec."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        await tasks.insert_task(
            "corrupt-v2",
            None,
            None,
            "same work",
            admission_fingerprint="v2:" + "0" * 64,
            autonomy="supervised",
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        with pytest.raises(TaskIdentityConflict):
            await manager.create(
                TaskSpec(
                    id="corrupt-v2",
                    objective="same work",
                    metadata={"autonomy": "supervised", "status": "RUNNING"},
                )
            )
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_valid_v2_fingerprint_retry_succeeds() -> None:
    """A valid v2 fingerprint retry with the same spec is idempotent."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        spec = TaskSpec(
            id="valid-v2",
            objective="same work",
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        first = await manager.create(spec)
        second = await manager.create(spec)
        assert first.id == second.id == "valid-v2"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_v2_fingerprint_mismatch_rejected_even_with_same_decoded_spec() -> None:
    """A v2 fingerprint mismatch must not be rescued by legacy equivalence."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        await tasks.insert_task(
            "mismatch-v2",
            None,
            None,
            "different work",
            admission_fingerprint=admission_fingerprint(
                TaskSpec(
                    id="mismatch-v2",
                    objective="different work",
                    metadata={"autonomy": "supervised"},
                )
            ),
            autonomy="supervised",
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        with pytest.raises(TaskIdentityConflict):
            await manager.create(
                TaskSpec(
                    id="mismatch-v2",
                    objective="same work",
                    metadata={"autonomy": "supervised", "status": "RUNNING"},
                )
            )
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_legacy_v1_fingerprint_retry_succeeds() -> None:
    """A v1 fingerprint from the same decoded spec is accepted as legacy."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        spec = TaskSpec(
            id="legacy-v1",
            objective="same work",
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        await tasks.insert_task(
            "legacy-v1",
            None,
            None,
            "same work",
            admission_fingerprint="v1:" + admission_fingerprint_v1(spec).removeprefix("v1:"),
            autonomy="supervised",
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        result = await manager.create(spec)
        assert result.id == "legacy-v1"
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_bare_hex_v1_fingerprint_retry_succeeds() -> None:
    """Legacy rows store bare 64-hex digests; they must retry as v1."""
    db = Database(":memory:")
    await db._ensure_ready()
    try:
        tasks = TaskStore(db)
        manager = TaskManager(task_store=tasks, events=EventStore(db))
        spec = TaskSpec(
            id="bare-v1",
            objective="same work",
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        # admission_fingerprint_v1 returns a prefixed string; the actual
        # legacy encoding stored in old rows was a bare hex digest.
        bare_digest = admission_fingerprint_v1(spec).removeprefix("v1:")
        await tasks.insert_task(
            "bare-v1",
            None,
            None,
            "same work",
            admission_fingerprint=bare_digest,
            autonomy="supervised",
            metadata={"autonomy": "supervised", "status": "RUNNING"},
        )
        result = await manager.create(spec)
        assert result.id == "bare-v1"
    finally:
        await db.close()
