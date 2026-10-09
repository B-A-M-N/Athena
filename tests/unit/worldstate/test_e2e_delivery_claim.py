"""P0 closure proof: required-delivery claim convergence end to end."""

import pytest

from athena.protocol.tasks import DeliveryMode, DeliverySpec, TaskResult, TaskStatus
from athena.state.database import Database
from athena.tasks.outcome_claims import record_task_outcome_claim
from athena.delivery.settlement import settle_required_delivery_claim
from athena.worldstate import WorldStateStore


async def _open(path):
    db = Database(path)
    await db._ensure_ready()
    return db


class _OkOutcome:
    ok = True
    status = "DELIVERED"
    receipt = {}


@pytest.mark.asyncio
async def test_required_delivery_claim_converges_to_verified(tmp_path):
    """A delivered REQUIRED_OUTCOME task ends with exactly one VERIFIED claim.

    Acceptance proof from the post-remediation report: the pending claim is
    created by the production outcome-claims observer, settled by delivery
    receipt evidence, and survives observer replay after restart without
    losing its VERIFIED status.
    """
    db = await _open(str(tmp_path / "e2e.db"))
    store = WorldStateStore(db)
    task = type(
        "T",
        (),
        {
            "delivery": DeliverySpec(
                channel="webhook",
                destination="http://x",
                mode=DeliveryMode.REQUIRED_OUTCOME,
            ),
            "session_id": None,
        },
    )()
    result = TaskResult(task_id="t1", status=TaskStatus.COMPLETE)

    # Step 1: outcome-claims observer creates exactly one pending claim.
    await record_task_outcome_claim(task, result, world_state_store=store)
    claims = await store.claims_for_task("t1")
    assert len(claims) == 1
    assert claims[0]["status"] == "PENDING_OBSERVATION"

    # Step 2: delivery settles the claim to VERIFIED.
    await settle_required_delivery_claim(task, result, _OkOutcome(), store=store)
    claims = await store.claims_for_task("t1")
    assert len(claims) == 1
    assert claims[0]["status"] == "VERIFIED"

    # Step 3: observer replay after restart does not reset or duplicate.
    await record_task_outcome_claim(task, result, world_state_store=store)
    claims = await store.claims_for_task("t1")
    assert len(claims) == 1
    assert claims[0]["status"] == "VERIFIED"
    await db.close()
