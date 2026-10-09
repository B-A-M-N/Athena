
from athena.state.database import Database
from athena.worldstate import WorldStateStore
from athena.protocol.tasks import DeliveryMode, DeliverySpec, TaskResult, TaskStatus
from athena.tasks.outcome_claims import record_task_outcome_claim
from athena.delivery.settlement import settle_required_delivery_claim


async def _open(path):
    import os
    if os.path.exists(path):
        os.remove(path)
    db = Database(path)
    await db._ensure_ready()
    return db


async def test_end_to_end_required_delivery_claim():
    db = await _open(str(__import__("pathlib").Path(__import__("tempfile").gettempdir()) / "athena_e2e_test.db"))
    store = WorldStateStore(db)
    task = type("T", (), {"delivery": DeliverySpec(channel="webhook", destination="http://x", mode=DeliveryMode.REQUIRED_OUTCOME), "session_id": None})()
    result = TaskResult(task_id="t1", status=TaskStatus.COMPLETE)
    await record_task_outcome_claim(task, result, world_state_store=store)
    claims = await store.claims_for_task("t1")
    assert len(claims) == 1
    assert claims[0]["status"] == "PENDING_OBSERVATION"

    class OkOutcome:
        ok = True
        status = "DELIVERED"
        receipt = {}

    await settle_required_delivery_claim(task, result, OkOutcome(), store=store)
    claims = await store.claims_for_task("t1")
    assert len(claims) == 1
    assert claims[0]["status"] == "VERIFIED"

    # Observer replay
    await record_task_outcome_claim(task, result, world_state_store=store)
    claims = await store.claims_for_task("t1")
    assert len(claims) == 1
    assert claims[0]["status"] == "VERIFIED"
    await db.close()
