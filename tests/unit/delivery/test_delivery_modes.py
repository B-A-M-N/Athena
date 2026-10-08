"""F8: required-outcome delivery gates VERIFIED outcome claims; best-effort does not."""

from types import SimpleNamespace

from athena.protocol.tasks import DeliveryMode, DeliverySpec, TaskResult, TaskStatus
from athena.tasks.outcome_claims import record_task_outcome_claim


class _Store:
    def __init__(self) -> None:
        self.saved = []

    async def save_claim(self, claim):
        self.saved.append(claim)


def _result() -> TaskResult:
    return TaskResult(task_id="t1", status=TaskStatus.COMPLETE)


def test_required_outcome_delivery_prevents_verified_claim():
    import asyncio

    store = _Store()
    task = SimpleNamespace(
        delivery=DeliverySpec(
            channel="webhook", destination="http://x", mode=DeliveryMode.REQUIRED_OUTCOME
        )
    )
    asyncio.run(record_task_outcome_claim(task, _result(), world_state_store=store))
    assert store.saved == []


def test_best_effort_delivery_records_pending_observation():
    import asyncio

    store = _Store()
    task = SimpleNamespace(
        delivery=DeliverySpec(channel="event_log", mode=DeliveryMode.BEST_EFFORT)
    )
    asyncio.run(record_task_outcome_claim(task, _result(), world_state_store=store))
    assert len(store.saved) == 1
    assert store.saved[0]["status"] == "PENDING_OBSERVATION"
