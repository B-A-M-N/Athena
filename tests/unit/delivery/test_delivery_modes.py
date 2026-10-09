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
    # P1-03: required delivery creates a pending delivery-specific claim.
    assert len(store.saved) == 1
    assert store.saved[0]["id"] == "claim_delivery:t1"
    assert store.saved[0]["status"] == "PENDING_OBSERVATION"


def test_best_effort_delivery_records_pending_observation():
    import asyncio

    store = _Store()
    task = SimpleNamespace(
        delivery=DeliverySpec(channel="event_log", mode=DeliveryMode.BEST_EFFORT)
    )
    asyncio.run(record_task_outcome_claim(task, _result(), world_state_store=store))
    assert len(store.saved) == 1
    assert store.saved[0]["status"] == "PENDING_OBSERVATION"


def test_repeated_observer_execution_is_idempotent_not_duplicate():
    """P1-01: the same task produces one logical claim, not duplicates."""
    import asyncio

    from athena.tasks.outcome_claims import record_task_outcome_claim

    store = _Store()
    task = SimpleNamespace(
        delivery=DeliverySpec(channel="event_log", mode=DeliveryMode.BEST_EFFORT)
    )
    asyncio.run(record_task_outcome_claim(task, _result(), world_state_store=store))
    asyncio.run(record_task_outcome_claim(task, _result(), world_state_store=store))
    assert len(store.saved) == 2  # upserted twice, same claim id
    assert store.saved[0]["id"] == store.saved[1]["id"]
    assert store.saved[0]["id"] == "claim_outcome:t1"


def test_outcome_claim_captures_dispatch_receipt_dependencies():
    """P1-01: external receipts and capability results become typed deps."""
    import asyncio

    from athena.tasks.outcome_claims import record_task_outcome_claim

    store = _Store()
    task = SimpleNamespace(
        delivery=DeliverySpec(channel="event_log", mode=DeliveryMode.BEST_EFFORT)
    )
    result = SimpleNamespace(
        task_id="t1",
        status=TaskStatus.COMPLETE,
        mutations=(),
        artifacts=(),
        metadata={
            "dispatch_receipt": {
                "call_id": "call-ext-1",
                "external_receipt": "receipt-ext-1",
            }
        },
    )
    asyncio.run(record_task_outcome_claim(task, result, world_state_store=store))
    assert len(store.saved) == 1
    refs = store.saved[0]["depends_on"]
    kinds = {ref["kind"] for ref in refs}
    assert "capability_result" in kinds
    assert "external_receipt" in kinds


def test_invalid_delivery_mode_is_rejected_not_downgraded():
    """P1-03: an invalid persisted mode must fail, not silently become BEST_EFFORT."""
    import pytest

    from athena.protocol.task_codec import TaskCodecError, decode_delivery

    with pytest.raises(TaskCodecError, match="invalid delivery mode"):
        decode_delivery({"channel": "webhook", "mode": "DEFINITELY_INVALID"})


def test_required_outcome_delivery_creates_pending_delivery_claim():
    """P1-03: required delivery creates a pending delivery-specific claim."""
    import asyncio

    store = _Store()
    task = SimpleNamespace(
        delivery=DeliverySpec(
            channel="webhook", destination="http://x", mode=DeliveryMode.REQUIRED_OUTCOME
        )
    )
    asyncio.run(record_task_outcome_claim(task, _result(), world_state_store=store))
    assert len(store.saved) == 1
    assert store.saved[0]["id"] == "claim_delivery:t1"
    assert store.saved[0]["status"] == "PENDING_OBSERVATION"
    assert store.saved[0]["evidence"]["kind"] == "required_delivery"


def test_delivery_manager_settles_required_delivery_claim_on_success():
    """P1-03: successful required delivery promotes the pending claim."""
    import asyncio

    from athena.delivery import DeliveryManager

    promoted = []

    class _WorldStore:
        async def verify_outcome_claim(self, claim_id, *, observation=None):
            promoted.append(claim_id)
            return "VERIFIED"

    class _Events:
        async def append_event(self, *a, **kw):
            return None

    manager = DeliveryManager(event_store=_Events(), world_state_store=_WorldStore())
    task = SimpleNamespace(
        delivery=DeliverySpec(channel="event_log", mode=DeliveryMode.REQUIRED_OUTCOME),
        session_id="s1",
    )
    asyncio.run(manager(task, _result()))
    assert promoted == ["claim_delivery:t1"]


def test_delivery_manager_leaves_required_delivery_claim_pending_on_failure():
    """P1-03: failed delivery does not promote the claim."""
    import asyncio

    from athena.delivery import DeliveryManager

    promoted = []

    class _WorldStore:
        async def verify_outcome_claim(self, claim_id, *, observation=None):
            promoted.append(claim_id)
            return "VERIFIED"

    class _NoEvents:
        pass

    manager = DeliveryManager(event_store=_NoEvents(), world_state_store=_WorldStore())
    task = SimpleNamespace(
        delivery=DeliverySpec(channel="carrier_pigeon", mode=DeliveryMode.REQUIRED_OUTCOME),
        session_id="s1",
    )
    asyncio.run(manager(task, _result()))
    assert promoted == []
