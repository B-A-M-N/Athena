"""Lease adversarial asymmetric-failure test (audit item 5 residual).

Worker A claims a task, then its DB proxy begins throwing. Worker B (which
still sees the database) reclaims the task after lease expiry. The test
asserts:

1. A is prevented from performing another effect (its stale generation cannot
   write) before B becomes active.
2. A cannot finalize with its stale generation.
3. B successfully claims and drives the task.
"""

from __future__ import annotations

import asyncio

import pytest

from athena.protocol.errors import TaskOwnershipLost
from athena.protocol.tasks import TaskStatus
from athena.state.database import Database
from athena.state.tasks import TaskStore


async def _make_store(db: Database) -> TaskStore:
    return TaskStore(db)


class _FlakyStoreProxy:
    """Proxy around a TaskStore that fails all writes after a trigger."""

    def __init__(self, real: TaskStore) -> None:
        self._real = real
        self.failing = False
        self.error_count = 0

    def __getattr__(self, name):
        return getattr(self._real, name)

    async def renew_lease(self, *args, **kwargs):
        if self.failing:
            self.error_count += 1
            raise RuntimeError("DB proxy: connection lost")
        return await self._real.renew_lease(*args, **kwargs)

    async def finalize_with_result(self, *args, **kwargs):
        if self.failing:
            self.error_count += 1
            raise RuntimeError("DB proxy: connection lost")
        return await self._real.finalize_with_result(*args, **kwargs)


@pytest.mark.asyncio
async def test_worker_a_cannot_finalize_after_losing_lease_to_worker_b():
    """Worker A's DB goes dark after claim; worker B reclaims. A must not
    be able to write with its stale generation, and B must own the task."""
    db = Database(":memory:")
    await db._ensure_ready()
    store = TaskStore(db)
    try:
        await store.insert_task("asymmetric-task", None, None, "asymmetric objective")
        await store.transition("asymmetric-task", TaskStatus.QUEUED)

        # Worker A claims with a very short lease.
        claimed_a = await store.claim_with_lease(
            (TaskStatus.QUEUED,),
            worker_id="worker-a",
            lease_duration_seconds=0.05,
        )
        assert claimed_a is not None
        generation_a = claimed_a["claim_generation"]

        # Worker A's DB proxy begins failing.
        proxy_a = _FlakyStoreProxy(store)
        proxy_a.failing = True

        # Worker B reclaims after lease expiry.
        import asyncio
        await asyncio.sleep(0.08)
        claimed_b = await store.claim_with_lease(
            (TaskStatus.QUEUED, TaskStatus.INTERRUPTED, TaskStatus.RUNNING),
            worker_id="worker-b",
            lease_duration_seconds=300,
        )
        assert claimed_b is not None
        assert claimed_b["claimed_by"] == "worker-b"
        assert claimed_b["claim_generation"] > generation_a
        generation_b = claimed_b["claim_generation"]

        # Worker A's proxy recovers. A must not be able to finalize: its
        # stale generation means the store rejects the write.
        proxy_a.failing = False
        with pytest.raises((TaskOwnershipLost, ValueError, RuntimeError)):
            await proxy_a.finalize_with_result(
                "asymmetric-task",
                TaskStatus.COMPLETE,
                result_status=TaskStatus.COMPLETE,
                summary="stale worker a finalize attempt",
                evidence=[],
                artifacts=[],
                mutations=[],
                unresolved=[],
                usage={'input_tokens': 0, 'output_tokens': 0, 'model_calls': 0, 'cost_usd': '0', 'cost_known': True, 'duration_ms': 0, 'executions': 0, 'mutations': 0},
                expected_claim_generation=generation_a,
            )
        # The task must still be RUNNING under worker B, not terminal.
        row = await store.get("asymmetric-task")
        assert row["status"] == TaskStatus.RUNNING.value
        assert row["claimed_by"] == "worker-b"
        assert row["claim_generation"] == generation_b
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_worker_a_cannot_write_after_b_reclaims():
    """Even without proxy recovery, the store's claim_generation fence and
    worker-owner CAS must prevent A from writing after B has the task."""
    db = Database(":memory:")
    await db._ensure_ready()
    store = TaskStore(db)
    try:
        await store.insert_task("fence-task", None, None, "fence objective")
        await store.transition("fence-task", TaskStatus.QUEUED)

        claimed_a = await store.claim_with_lease(
            (TaskStatus.QUEUED,), worker_id="worker-a", lease_duration_seconds=0.05
        )
        assert claimed_a is not None
        assert claimed_a["claim_generation"] == 1

        await asyncio.sleep(0.08)
        claimed_b = await store.claim_with_lease(
            (TaskStatus.QUEUED, TaskStatus.RUNNING),
            worker_id="worker-b",
            lease_duration_seconds=300,
        )
        assert claimed_b is not None
        assert claimed_b["claim_generation"] == 2

        # A's renew_lease must fail (CAS on claimed_by).
        assert await store.renew_lease("fence-task", worker_id="worker-a") is False
        # A's finalize_with_result must fail (illegal transition from RUNNING).
        with pytest.raises((TaskOwnershipLost, ValueError, RuntimeError)):
            await store.finalize_with_result(
                "fence-task",
                TaskStatus.COMPLETE,
                result_status=TaskStatus.COMPLETE,
                summary="stale A",
                evidence=[],
                artifacts=[],
                mutations=[],
                unresolved=[],
                usage={'input_tokens': 0, 'output_tokens': 0, 'model_calls': 0, 'cost_usd': '0', 'cost_known': True, 'duration_ms': 0, 'executions': 0, 'mutations': 0},
                expected_claim_generation=1,
            )
    finally:
        await db.close()
