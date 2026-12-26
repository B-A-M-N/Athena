"""AVI-R90-004/005 regressions: fenced ownership of submission reservations.

R90-004: a duplicate waiting on a reserved admission must NOT take over
admission merely because its wait timed out — a timeout is not proof the
original owner is dead. Takeover is a transactional compare-and-swap on the
binding row, reachable only through the reconciliation entrypoint.

R90-005: a reservation is released only after authoritative NON-creation;
an exception after the task row committed (or whose outcome is unknown)
retains the binding in ``reconciliation-required`` state for recovery.
"""

from __future__ import annotations

import asyncio
import os

import httpx
import pytest

from athena.api.app import create_app
from athena.protocol.tasks import AgentRequest
from athena.service.service import AthenaService

PRINCIPAL = "local"


def _request(session_id: str, prompt: str) -> AgentRequest:
    return AgentRequest(prompt=prompt, session_id=session_id)


def _instrument_inserts(
    service: AthenaService,
    *,
    delay: float = 0.0,
    fail_after_persist: bool = False,
) -> dict:
    """Wrap TaskStore.insert_task: count admission attempts; optionally delay
    the durable commit (an interrupted/slow admission window) or fail AFTER
    the row commits (exception after task persistence, AVI-R90-005)."""
    store = service._store_tasks
    original = store.insert_task
    stats = {"inserts": 0}

    async def instrumented(task_id, *args, **kwargs):
        stats["inserts"] += 1
        if delay:
            await asyncio.sleep(delay)
        await original(task_id, *args, **kwargs)
        if fail_after_persist:
            raise RuntimeError("simulated loss after task persistence (AVI-R90-005)")

    store.insert_task = instrumented
    return stats


# --------------------------------------------------------------------- #
# AVI-R90-004: duplicates never take over via timeout
# --------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_delayed_original_duplicate_gets_pending_not_takeover():
    # The original admission is delayed inside intake. The duplicate's
    # bounded wait expires BEFORE the task row exists: it must return an
    # explicit PENDING disposition — never submit (take over admission)
    # merely because time passed — and exactly ONE admission attempt and
    # ONE task row must result.
    service = AthenaService.in_memory()
    await service.start()
    try:
        stats = _instrument_inserts(service, delay=1.0)
        bindings = service._store_submission_bindings
        request = _request("s-delay", "delayed work")
        winner = asyncio.create_task(
            service.submit_idempotent(
                request,
                submission_id="sub-delay",
                request_digest="digest-delay",
                principal_id=PRINCIPAL,
                wait=False,
            )
        )
        await asyncio.sleep(0.1)  # the winner has reserved and is mid-admission
        receipt = await service.submit_idempotent(
            request,
            submission_id="sub-delay",
            request_digest="digest-delay",
            principal_id=PRINCIPAL,
            wait=False,
            duplicate_wait=0.25,
        )
        assert receipt["pending"] is True, receipt
        assert receipt["task"] is None
        winner_receipt = await winner
        assert winner_receipt["task"] is not None
        assert receipt["task_id"] == winner_receipt["task_id"]

        rows = await service._store_tasks.list_by_session("s-delay")
        assert len(rows) == 1, [r["id"] for r in rows]
        assert stats["inserts"] == 1, "a timed-out duplicate must never attempt admission"
        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-delay"
        )
        assert binding["admitted"] is True
        assert binding["claim_state"] == "admitted"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_http_duplicate_returns_explicit_pending_response():
    # The HTTP caller can surface the pending disposition explicitly while
    # the original admission is still in flight, and a later identical retry
    # ADOPTS the now-admitted task.
    service = AthenaService.in_memory()
    await service.start()
    service._submission_duplicate_wait = 0.2
    try:
        stats = _instrument_inserts(service, delay=0.8)
        app = create_app(service)
        body = {"prompt": "http pending", "session_id": "s-http-p", "submission_id": "sub-http-p"}

        async def post():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post("/v1/tasks", json=body)

        winner, duplicate = await asyncio.gather(post(), post())
        assert sorted([winner.status_code, duplicate.status_code]) == [202, 503], (
            winner.status_code,
            duplicate.status_code,
            duplicate.text,
        )
        pending_response = duplicate if duplicate.status_code == 503 else winner
        payload = pending_response.json()
        assert payload["pending"] is True
        assert payload["code"] == "submission_pending"

        rows = await service._store_tasks.list_by_session("s-http-p")
        assert len(rows) == 1
        retry = await post()
        assert retry.status_code == 202, retry.text
        assert retry.json()["task_id"] == rows[0]["id"]
        assert stats["inserts"] == 1
    finally:
        await service.stop()


# --------------------------------------------------------------------- #
# AVI-R90-004: reconciliation entrypoint, CAS-fenced takeover
# --------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_reconciliation_before_task_creation_admits_once_under_same_id():
    # A reservation whose task row never materialized is an interrupted
    # admission. Multiple concurrent recovery callers: exactly ONE resumes
    # admission (one CAS winner), under the SAME reserved task id.
    service = AthenaService.in_memory()
    await service.start()
    try:
        stats = _instrument_inserts(service)
        bindings = service._store_submission_bindings
        reserved_id = "task-rec-before"
        await bindings.reserve_before_task(
            principal_id=PRINCIPAL,
            submission_id="sub-rec-before",
            request_digest="digest-rec-before",
            task_id=reserved_id,
        )
        request = _request("s-rec-before", "interrupted before creation")

        async def recover():
            return await service.recover_submission_binding(
                request,
                submission_id="sub-rec-before",
                request_digest="digest-rec-before",
                principal_id=PRINCIPAL,
            )

        receipts = await asyncio.gather(recover(), recover(), recover())
        assert all(r["task_id"] == reserved_id for r in receipts)
        # Every caller ends with the task (the CAS winner admits it, the
        # losers adopt it); exactly ONE actually attempted admission.
        assert all(r["task"] is not None for r in receipts)
        assert stats["inserts"] == 1, receipts

        rows = await service._store_tasks.list_by_session("s-rec-before")
        assert len(rows) == 1, [r["id"] for r in rows]
        assert rows[0]["id"] == reserved_id
        assert stats["inserts"] == 1
        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-rec-before"
        )
        assert binding["admitted"] is True
        assert binding["claim_state"] == "admitted"
        assert binding["claim_generation"] == 1
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_recovery_cas_race_admits_exactly_once():
    # Same interrupted admission, but the CAS winner's admission is SLOW:
    # racing recovery callers must not win a second admission while the
    # winner is resuming — exactly one insert attempt, one task row, the
    # generation fenced exactly once, and late callers ADOPT.
    service = AthenaService.in_memory()
    await service.start()
    try:
        stats = _instrument_inserts(service, delay=0.4)
        bindings = service._store_submission_bindings
        reserved_id = "task-rec-race"
        await bindings.reserve_before_task(
            principal_id=PRINCIPAL,
            submission_id="sub-rec-race",
            request_digest="digest-rec-race",
            task_id=reserved_id,
        )
        request = _request("s-rec-race", "raced recovery")

        async def recover():
            return await service.recover_submission_binding(
                request,
                submission_id="sub-rec-race",
                request_digest="digest-rec-race",
                principal_id=PRINCIPAL,
            )

        receipts = await asyncio.gather(recover(), recover(), recover(), recover())
        # Every caller ends with the task; exactly ONE attempted admission
        # (the CAS winner resumed it, the losers adopted the same row).
        assert all(r["task"] is not None for r in receipts)
        assert all(r["task_id"] == reserved_id for r in receipts)
        assert stats["inserts"] == 1

        rows = await service._store_tasks.list_by_session("s-rec-race")
        assert len(rows) == 1 and rows[0]["id"] == reserved_id
        assert stats["inserts"] == 1
        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-rec-race"
        )
        assert binding["admitted"] is True
        assert binding["claim_state"] == "admitted"
        assert binding["claim_generation"] == 1

        # A later recovery caller ADOPTS the admitted task; no new CAS
        # increment, no new admission.
        late = await recover()
        assert late["task"] is not None
        assert late["task_id"] == reserved_id
        assert stats["inserts"] == 1
        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-rec-race"
        )
        assert binding["claim_generation"] == 1
    finally:
        await service.stop()


# --------------------------------------------------------------------- #
# AVI-R90-004/005: adoption after creation; retention on uncertainty
# --------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_interrupted_after_task_creation_is_adopted_binding_converges():
    # Crash AFTER the task row committed but BEFORE the binding was marked
    # admitted: a retry ADOPTS the existing task — no second task — and the
    # binding converges to admitted.
    service = AthenaService.in_memory()
    await service.start()
    try:
        stats = _instrument_inserts(service)
        bindings = service._store_submission_bindings
        reserved_id = "task-rec-after"
        await bindings.reserve_before_task(
            principal_id=PRINCIPAL,
            submission_id="sub-rec-after",
            request_digest="digest-rec-after",
            task_id=reserved_id,
        )
        await service._sessions.create("s-rec-after", metadata={"origin": "test"})
        await service._store_tasks.insert_task(
            reserved_id, "s-rec-after", None, "created before the crash"
        )
        request = _request("s-rec-after", "interrupted after creation")

        receipt = await service.submit_idempotent(
            request,
            submission_id="sub-rec-after",
            request_digest="digest-rec-after",
            principal_id=PRINCIPAL,
        )
        assert receipt["reconciled"] is True
        assert receipt["task_id"] == reserved_id

        rows = await service._store_tasks.list_by_session("s-rec-after")
        assert len(rows) == 1
        assert stats["inserts"] == 1
        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-rec-after"
        )
        assert binding["admitted"] is True
        assert binding["claim_state"] == "admitted"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_exception_after_persistence_retains_reservation_for_recovery():
    # AVI-R90-005: the winner's intake fails AFTER the task row committed
    # (enqueue failure, response loss). The reservation must NOT be released
    # — releasing would let a retry create a SECOND task under the same
    # client identity. The binding is retained in reconciliation-required
    # state; recovery adopts the existing task and converges.
    service = AthenaService.in_memory()
    await service.start()
    try:
        stats = _instrument_inserts(service, fail_after_persist=True)
        bindings = service._store_submission_bindings
        request = _request("s-retain", "work that lost its ack")
        with pytest.raises(RuntimeError, match="after task persistence"):
            await service.submit_idempotent(
                request,
                submission_id="sub-retain",
                request_digest="digest-retain",
                principal_id=PRINCIPAL,
            )

        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-retain"
        )
        assert binding is not None, (
            "reservation must be retained when creation outcome is not provably negative"
        )
        assert binding["claim_state"] == "reconciliation-required"
        rows = await service._store_tasks.list_by_session("s-retain")
        assert len(rows) == 1

        # Recovery (not re-creation) resolves the retained reservation.
        receipt = await service.recover_submission_binding(
            request,
            submission_id="sub-retain",
            request_digest="digest-retain",
            principal_id=PRINCIPAL,
        )
        assert receipt["reconciled"] is True
        assert receipt["task_id"] == rows[0]["id"]
        rows = await service._store_tasks.list_by_session("s-retain")
        assert len(rows) == 1
        assert stats["inserts"] == 1
        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-retain"
        )
        assert binding["admitted"] is True
        assert binding["claim_state"] == "admitted"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_recovery_completes_admission_when_outcome_was_unknown_and_row_absent():
    # AVI-R90-005 follow-through: the marker was set with an UNKNOWN
    # outcome, and the task row turns out NOT to exist (the loss was real,
    # e.g. a lost ack before the row hit disk). Recovery re-arms the
    # binding under the CAS fence and completes the admission ONCE under
    # the SAME reserved task id — even with concurrent recovery callers.
    service = AthenaService.in_memory()
    await service.start()
    try:
        stats = _instrument_inserts(service)
        bindings = service._store_submission_bindings
        reserved_id = "task-rec-unknown"
        await bindings.reserve_before_task(
            principal_id=PRINCIPAL,
            submission_id="sub-rec-unknown",
            request_digest="digest-rec-unknown",
            task_id=reserved_id,
        )
        # The owner died with an UNKNOWN creation outcome and no row.
        await bindings.mark_reconciliation_required(
            principal_id=PRINCIPAL, submission_id="sub-rec-unknown"
        )
        request = _request("s-rec-unknown", "unknown-outcome work")

        async def recover():
            return await service.recover_submission_binding(
                request,
                submission_id="sub-rec-unknown",
                request_digest="digest-rec-unknown",
                principal_id=PRINCIPAL,
            )

        receipts = await asyncio.gather(recover(), recover(), recover())
        assert all(r["task_id"] == reserved_id for r in receipts)
        assert all(r["task"] is not None for r in receipts)
        assert stats["inserts"] == 1
        rows = await service._store_tasks.list_by_session("s-rec-unknown")
        assert len(rows) == 1 and rows[0]["id"] == reserved_id
        binding = await bindings.find(
            principal_id=PRINCIPAL, submission_id="sub-rec-unknown"
        )
        assert binding["admitted"] is True
        assert binding["claim_state"] == "admitted"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_persisted_rows_are_readable_and_cas_refuses_stale_generation(tmp_path):
    # The durable claim state survives a service restart (same DB), and the
    # takeover CAS refuses a stale observed generation — the fencing token
    # is durable, not in-memory.
    import tempfile

    from athena.service.config import AthenaConfig, ProviderConfig

    tmp = tempfile.mkdtemp(prefix="athena-ws-")
    config = AthenaConfig(
        db_path=str(tmp_path / "athena-claim.db"),
        workspace_root=tmp,
        artifact_root=os.path.join(tmp, "artifacts"),
        providers=(ProviderConfig(kind="fake", name="fake", extra={}),),
    )
    service = AthenaService(config=config)
    await service.start()
    try:
        bindings = service._store_submission_bindings
        await bindings.reserve_before_task(
            principal_id=PRINCIPAL,
            submission_id="sub-gen",
            request_digest="digest-gen",
            task_id="task-gen",
        )
    finally:
        await service.stop()

    rebuilt = AthenaService(config=config)
    await rebuilt.start()
    try:
        bindings = rebuilt._store_submission_bindings
        row = await bindings._db.fetch_one(
            "SELECT * FROM task_submission_bindings WHERE principal_id = ? AND submission_id = ?",
            (PRINCIPAL, "sub-gen"),
        )
        assert row["claim_state"] == "reserved"
        assert row["claim_generation"] == 0
        # Advance the durable generation (simulating a won takeover), then
        # verify a stale-generation CAS is refused.
        await bindings.claim_for_reconciliation(
            principal_id=PRINCIPAL, submission_id="sub-gen", expected_claim_generation=0
        )
        lost = await bindings.claim_for_reconciliation(
            principal_id=PRINCIPAL, submission_id="sub-gen", expected_claim_generation=0
        )
        assert lost is None
        binding = await bindings.find(principal_id=PRINCIPAL, submission_id="sub-gen")
        assert binding["claim_generation"] == 1
        assert binding["claim_state"] == "reserved"
    finally:
        await rebuilt.stop()
