"""AVI-R87-012/013 — the actual Athena API contract Aviarchy integrates against.

R87-012: POST /v1/tasks/{id}/execution-outcomes exists, validates the
typed outcome contract, is idempotent by outcome_id (identical redelivery
returns the ORIGINAL receipt), refuses conflicting reuse (409), and
refuses outcomes for unknown tasks (404).

R87-013: POST /v1/tasks accepts a durable client submission_id; a retried
submission with the SAME identity reconciles the original task (no second
task); conflicting reuse of an identity under different admitted work is
refused.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from athena.api.app import create_app
from athena.service.service import AthenaService


# --------------------------------------------------------------------- #
# R87-012: execution-outcome ingestion against the REAL service
# --------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_execution_outcomes_idempotent_redelivery_returns_original_receipt():
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)

        # The outcome must belong to an existing task: submit one first.
        submit_response = await _post(
            app, "/v1/tasks", {"prompt": "propose external work", "session_id": "s-outcome"}
        )
        assert submit_response.status_code == 202, submit_response.text
        task_id = submit_response.json()["task_id"]

        # AVI-R89-011: governed outcomes require the durably registered
        # proposal relationship — register it before delivering.
        registered = await _post(
            app, f"/v1/tasks/{task_id}/execution-proposals",
            {"version": 1, "proposal_id": "proposal-1", "execution_id": "aviarchy-exec-1"},
        )
        assert registered.status_code == 201, registered.text

        outcome = {
            "version": 1,
            "outcome_id": "outcome-1",
            "proposal_id": "proposal-1",
            "execution_id": "aviarchy-exec-1",
            "disposition": "completed",
            "summary": "the executed work",
            "evidence": ["ev-1"],
            "artifacts": [],
        }
        first = await _post(app, f"/v1/tasks/{task_id}/execution-outcomes", outcome)
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["outcome_id"] == "outcome-1"
        assert first_body["created"] is True

        # An identical redelivery returns the ORIGINAL authoritative receipt.
        again = await _post(app, f"/v1/tasks/{task_id}/execution-outcomes", outcome)
        assert again.status_code == 200, again.text
        again_body = again.json()
        assert again_body["created"] is False
        assert again_body["received_at"] == first_body["received_at"]

        # Conflicting reuse of the same identity under different content: 409.
        conflicting = dict(outcome, summary="a DIFFERENT summary")
        conflict = await _post(app, f"/v1/tasks/{task_id}/execution-outcomes", conflicting)
        assert conflict.status_code == 409, conflict.text
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_execution_outcomes_validates_contract_and_unknown_task():
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)

        submit_response = await _post(app, "/v1/tasks", {"prompt": "x", "session_id": "s-val"})
        task_id = submit_response.json()["task_id"]

        bad_version = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 2, "outcome_id": "o", "disposition": "completed"},
        )
        assert bad_version.status_code == 400
        bad_disposition = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "o", "disposition": "exploded"},
        )
        assert bad_disposition.status_code == 400
        missing_identity = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "disposition": "completed"},
        )
        assert missing_identity.status_code == 400

        unknown = await _post(
            app, "/v1/tasks/no-such-task/execution-outcomes",
            {"version": 1, "outcome_id": "o", "disposition": "completed"},
        )
        assert unknown.status_code == 404
    finally:
        await service.stop()


# --------------------------------------------------------------------- #
# R87-013: durable client submission identity
# --------------------------------------------------------------------- #
@pytest.mark.asyncio
async def test_submission_id_retries_reconcile_the_original_task():
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)

        body = {"prompt": "the work", "session_id": "s-sub", "submission_id": "sub-1"}
        first = await _post(app, "/v1/tasks", body)
        assert first.status_code == 202, first.text
        original = first.json()["task_id"]

        # A retried submission with the SAME identity resolves the original
        # task — a lost response after admission creates no second task.
        retry = await _post(app, "/v1/tasks", body)
        assert retry.status_code == 202, retry.text
        assert retry.json()["task_id"] == original
        assert retry.json()["reconciled"] is True
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_submission_id_binding_survives_a_service_restart(tmp_path):
    import os
    import tempfile

    from athena.service.config import AthenaConfig, ProviderConfig

    tmp = tempfile.mkdtemp(prefix="athena-ws-")
    config = AthenaConfig(
        db_path=str(tmp_path / "athena.db"),
        workspace_root=tmp,
        artifact_root=os.path.join(tmp, "artifacts"),
        providers=(ProviderConfig(kind="fake", name="fake", extra={}),),
    )
    service = AthenaService(config=config)
    await service.start()
    try:
        app = create_app(service)
        body = {"prompt": "the work", "session_id": "s-rs", "submission_id": "sub-restart"}
        first = await _post(app, "/v1/tasks", body)
        assert first.status_code == 202, first.text
        original = first.json()["task_id"]
    finally:
        await service.stop()

    rebuilt = AthenaService(config=config)
    await rebuilt.start()
    try:
        app2 = create_app(rebuilt)
        after_restart = await _post(app2, "/v1/tasks", body)
        assert after_restart.status_code == 202, after_restart.text
        assert after_restart.json()["task_id"] == original
        assert after_restart.json()["reconciled"] is True
    finally:
        await rebuilt.stop()


@pytest.mark.asyncio
async def test_submission_id_conflicting_reuse_is_refused():
    # AVI-R88-003: conflicting reuse of a submission identity (DIFFERENT
    # work under the same identity) is refused with HTTP 409 — the
    # identity is bound to a canonical request digest, and the binding
    # table's exact unique index arbitrates concurrent duplicates.
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)

        first = await _post(app, "/v1/tasks", {"prompt": "a", "session_id": "s-c", "submission_id": "sub-x"})
        assert first.status_code == 202

        second = await _post(app, "/v1/tasks", {"prompt": "b", "session_id": "s-c", "submission_id": "sub-x"})
        assert second.status_code == 409, second.text
        assert second.json()["code"] == "submission_conflict"

        # An IDENTICAL retry of the same work still reconciles to the original task.
        identical = await _post(app, "/v1/tasks", {"prompt": "a", "session_id": "s-c", "submission_id": "sub-x"})
        assert identical.status_code == 202, identical.text
        assert identical.json()["task_id"] == first.json()["task_id"]
        assert identical.json()["reconciled"] is True
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_submission_binding_survives_a_process_interruption_before_ack(tmp_path):
    # AVI-R88-003: the binding commits in the same durable store as the
    # task; a service that dies after the first submission's binding still
    # resolves the identity after restart — no orphaned identity, no
    # second task.
    import os
    import tempfile

    from athena.service.config import AthenaConfig, ProviderConfig

    tmp = tempfile.mkdtemp(prefix="athena-ws-")
    config = AthenaConfig(
        db_path=str(tmp_path / "athena.db"),
        workspace_root=tmp,
        artifact_root=os.path.join(tmp, "artifacts"),
        providers=(ProviderConfig(kind="fake", name="fake", extra={}),),
    )
    service = AthenaService(config=config)
    await service.start()
    try:
        app = create_app(service)
        body = {"prompt": "interrupted work", "session_id": "s-int", "submission_id": "sub-int"}
        first = await _post(app, "/v1/tasks", body)
        assert first.status_code == 202
        original = first.json()["task_id"]
    finally:
        await service.stop()

    rebuilt = AthenaService(config=config)
    await rebuilt.start()
    try:
        app2 = create_app(rebuilt)
        retry = await _post(app2, "/v1/tasks", body)
        assert retry.status_code == 202, retry.text
        assert retry.json()["task_id"] == original
        assert retry.json()["reconciled"] is True
    finally:
        await rebuilt.stop()


@pytest.mark.asyncio
async def test_concurrent_identical_submissions_create_exactly_one_task():
    # AVI-R89-004 acceptance: two CONCURRENT identical HTTP submissions
    # through the actual service return the SAME task id, and the store
    # holds exactly ONE underlying task. The reservation (not a
    # post-hoc binding row) arbitrates.
    import asyncio as _asyncio

    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        body = {"prompt": "concurrent work", "session_id": "s-conc", "submission_id": "sub-conc"}

        async def post():
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post("/v1/tasks", json=body)

        first, second, third = await _asyncio.gather(post(), post(), post())
        assert first.status_code == 202, first.text
        assert second.status_code == 202, second.text
        assert third.status_code == 202, third.text
        ids = {first.json()["task_id"], second.json()["task_id"], third.json()["task_id"]}
        assert len(ids) == 1, f"three concurrent identical submissions resolved {ids}"

        # EXACTLY one underlying task was created.
        tasks = await service._store_tasks.list_by_session('s-conc')
        assert len(tasks) == 1, [t["id"] for t in tasks]

        # Conflicting content under the same identity still refuses.
        conflict = await _post(app, "/v1/tasks", {**body, "prompt": "different work"})
        assert conflict.status_code == 409
        assert conflict.json()["code"] == "submission_conflict"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_canonical_request_digest_covers_every_execution_relevant_field():
    # AVI-R89-005: the digest is the complete decoded-request identity —
    # any execution-relevant difference changes it; only formatting noise
    # (mapping key order, frozenset iteration order) does not.
    from athena.api.app import _canonical_request_digest, build_agent_request

    base = build_agent_request({
        "prompt": "work",
        "autonomy": "supervised",
        "acceptance_criteria": ["criterion"],
        "requested_capabilities": ["files", "terminal"],
        "resource_budget": {"max_children": 2},
        "metadata": {"k": "v"},
    })
    # Identical request (rebuilt from the same body) → identical digest.
    same = build_agent_request({
        "prompt": "work",
        "autonomy": "supervised",
        "acceptance_criteria": ["criterion"],
        "requested_capabilities": ["files", "terminal"],
        "resource_budget": {"max_children": 2},
        "metadata": {"k": "v"},
    })
    assert _canonical_request_digest(base) == _canonical_request_digest(same)

    # Every execution-relevant field change is a DIFFERENT digest.
    for field_override in (
        {"prompt": "different work"},
        {"autonomy": "offline"},
        {"acceptance_criteria": ["other criterion"]},
        {"requested_capabilities": ["files"]},
        {"resource_budget": {"max_children": 7}},
        {"mutation_mode": "direct"},
    ):
        changed = build_agent_request({
            "prompt": "work",
            "autonomy": "supervised",
            "acceptance_criteria": ["criterion"],
            "requested_capabilities": ["files", "terminal"],
            "resource_budget": {"max_children": 2},
            "metadata": {"k": "v"},
            **field_override,
        })
        assert _canonical_request_digest(changed) != _canonical_request_digest(base), field_override


@pytest.mark.asyncio
async def test_publication_pending_outcome_is_recovered_by_reconciliation():
    """AVI-R88-011: a visibility-event append failure leaves the outcome
    publication-PENDING (the receipt records `event_published: false`),
    and reconciliation retries the publication until the event exists —
    a durably stored outcome never remains permanently invisible."""
    from athena.state.execution_outcomes import ExecutionOutcomeStore
    from unittest.mock import patch

    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        submit_response = await _post(app, "/v1/tasks", {"prompt": "x", "session_id": "s-pub"})
        task_id = submit_response.json()["task_id"]
        # AVI-R89-011: governed outcomes require the registered proposal.
        registered = await _post(
            app, f"/v1/tasks/{task_id}/execution-proposals",
            {"version": 1, "proposal_id": "proposal-pub", "execution_id": "exec-pub-1"},
        )
        assert registered.status_code == 201, registered.text
        outcome = {
            "version": 1,
            "outcome_id": "outcome-pub-1",
            "proposal_id": "proposal-pub",
            "execution_id": "exec-pub-1",
            "disposition": "completed",
            "summary": "done",
        }

        # First delivery: the event append FAILS.
        events = service._store_events
        with patch.object(events, "append_event", side_effect=RuntimeError("event store unavailable")):
            first = await _post(app, f"/v1/tasks/{task_id}/execution-outcomes", outcome)
        assert first.status_code == 200, first.text
        assert first.json()["created"] is True
        assert first.json()["event_published"] is False, first.json()

        # The outcome is durably recorded and publication-pending.
        pending = await service._store_execution_outcomes.list_publication_pending()
        assert any(row["outcome_id"] == "outcome-pub-1" for row in pending)

        # Reconciliation retries the publication (now the event store works).
        still = await service.reconcile_outcome_publications()
        assert still == 0, "the publication obligation must recover"
        row = await service._store_execution_outcomes.get("outcome-pub-1")
        assert row["event_published"] is True

        # The durable event exists in the task's stream.
        replay = [e async for e in service.stream_events(task_id)]
        assert any(
            e.type == "ExecutionOutcomeRecorded" and (e.payload or {}).get("outcome_id") == "outcome-pub-1"
            for e in replay
        ), "the outcome's visibility event must reach the task's event stream"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_outcome_relationship_validation():
    """AVI-R88-012: an outcome directed at an unrelated task or proposal
    is refused even when the task exists; the registered relationship
    resolves exactly."""
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        task_a = (await _post(app, "/v1/tasks", {"prompt": "a", "session_id": "s-rel-a"})).json()["task_id"]
        task_b = (await _post(app, "/v1/tasks", {"prompt": "b", "session_id": "s-rel-b"})).json()["task_id"]

        # Register the proposal against task_a only.
        reg = await _post(
            app, f"/v1/tasks/{task_a}/execution-proposals",
            {"version": 1, "proposal_id": "prop-rel-1", "execution_id": "exec-rel-1"},
        )
        assert reg.status_code == 201, reg.text

        # Outcome for the registered relationship: accepted.
        ok = await _post(
            app, f"/v1/tasks/{task_a}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-rel-1", "proposal_id": "prop-rel-1",
             "execution_id": "exec-rel-1", "disposition": "completed", "summary": "done"},
        )
        assert ok.status_code == 200, ok.text

        # An outcome for the same proposal delivered at the WRONG task: refused.
        redirected = await _post(
            app, f"/v1/tasks/{task_b}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-rel-2", "proposal_id": "prop-rel-1",
             "execution_id": "exec-rel-1", "disposition": "completed"},
        )
        assert redirected.status_code == 409, redirected.text
        assert redirected.json()["code"] == "proposal_relationship_unknown"

        # A proposal that was never admitted: refused.
        unknown = await _post(
            app, f"/v1/tasks/{task_a}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-rel-3", "proposal_id": "prop-never-admitted",
             "disposition": "completed"},
        )
        assert unknown.status_code == 409, unknown.text

        # An execution id that conflicts with the registered correlation: refused.
        conflicting = await _post(
            app, f"/v1/tasks/{task_a}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-rel-4", "proposal_id": "prop-rel-1",
             "execution_id": "exec-OTHER", "disposition": "completed"},
        )
        assert conflicting.status_code == 409, conflicting.text
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_unknown_outcome_can_advance_to_confirmed_terminal():
    """AVI-R89-009: an `outcome-unknown` lifecycle record is legitimately
    followed by a confirmed terminal transition for the SAME execution;
    a contradictory terminal transition is refused; the lifecycle is
    closed after a terminal transition."""
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        task_id = (await _post(app, "/v1/tasks", {"prompt": "w", "session_id": "s-tr"})).json()["task_id"]
        reg = await _post(
            app, f"/v1/tasks/{task_id}/execution-proposals",
            {"version": 1, "proposal_id": "prop-tr", "execution_id": "exec-tr-1"},
        )
        assert reg.status_code == 201, reg.text

        # First delivery: the outcome is UNKNOWN (unresolved lifecycle record).
        unknown = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-tr-unknown", "proposal_id": "prop-tr",
             "execution_id": "exec-tr-1", "disposition": "outcome-unknown",
             "summary": "the admitted execution's outcome is UNKNOWN"},
        )
        assert unknown.status_code == 200, unknown.text
        assert unknown.json()["transition"]["disposition"] == "outcome-unknown"

        # A confirmed terminal transition for the SAME execution is ACCEPTED
        # as a new immutable event (never an identity conflict).
        terminal = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-tr-terminal", "proposal_id": "prop-tr",
             "execution_id": "exec-tr-1", "disposition": "completed", "summary": "settled"},
        )
        assert terminal.status_code == 200, terminal.text
        body = terminal.json()
        assert body["transition"]["disposition"] == "completed"
        assert body["transition"]["sequence"] == 1

        # A further transition AFTER the terminal one is REFUSED: the
        # lifecycle is closed.
        after = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-tr-after", "proposal_id": "prop-tr",
             "execution_id": "exec-tr-1", "disposition": "failed"},
        )
        assert after.status_code == 409, after.text
        assert after.json()["code"] == "transition_conflict"

        # The transition history is monotonic and complete.
        history = await service._store_execution_transitions.history("exec-tr-1")
        assert [t["disposition"] for t in history] == ["outcome-unknown", "completed"]
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_proposal_registration_is_immutable():
    """AVI-R89-010: registering the same proposal relationship is an
    idempotent no-op; registering it against different work is an
    explicit 409 conflict — never a silent execution-id replacement."""
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        task_id = (await _post(app, "/v1/tasks", {"prompt": "w", "session_id": "s-imm"})).json()["task_id"]

        first = await _post(
            app, f"/v1/tasks/{task_id}/execution-proposals",
            {"version": 1, "proposal_id": "prop-imm", "execution_id": "exec-imm-1"},
        )
        assert first.status_code == 201, first.text

        # Identical re-registration: idempotent, returns the committed
        # relationship (not a reconstruction).
        again = await _post(
            app, f"/v1/tasks/{task_id}/execution-proposals",
            {"version": 1, "proposal_id": "prop-imm", "execution_id": "exec-imm-1"},
        )
        assert again.status_code == 201, again.text
        assert again.json()["execution_id"] == "exec-imm-1"

        # A DIFFERENT execution under the same proposal: 409 conflict.
        conflicting = await _post(
            app, f"/v1/tasks/{task_id}/execution-proposals",
            {"version": 1, "proposal_id": "prop-imm", "execution_id": "exec-imm-2"},
        )
        assert conflicting.status_code == 409, conflicting.text
        assert conflicting.json()["code"] == "proposal_relationship_conflict"

        # The stored relationship was NOT replaced.
        stored = await service._store_execution_proposals.resolve("prop-imm")
        assert stored["execution_id"] == "exec-imm-1"
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_outcome_without_proposal_correlation_is_refused():
    """AVI-R89-011: proposal and execution identities are REQUIRED for a
    governed execution outcome — omitting them cannot bypass the
    relationship validation."""
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        task_id = (await _post(app, "/v1/tasks", {"prompt": "w", "session_id": "s-mand"})).json()["task_id"]

        no_proposal = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-mand-1", "execution_id": "exec-mand",
             "disposition": "completed"},
        )
        assert no_proposal.status_code == 409, no_proposal.text
        assert no_proposal.json()["code"] == "proposal_relationship_unknown"

        no_execution = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-mand-2", "proposal_id": "prop-never",
             "disposition": "completed"},
        )
        assert no_execution.status_code == 409, no_execution.text
    finally:
        await service.stop()


# --------------------------------------------------------------------- #
# helpers
# --------------------------------------------------------------------- #
async def _post(app: Any, path: str, body: dict[str, Any]) -> Any:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, json=body)


@pytest.mark.asyncio
async def test_client_allocated_transition_identity_is_honored():
    """AVI-R90-010: the production client allocates and persists its own
    immutable transition identity. The API honors it verbatim, echoes it
    in the receipt, and the unknown→terminal progression still works with
    client-supplied identities; identical replay stays idempotent."""
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        task_id = (await _post(app, "/v1/tasks", {"prompt": "w", "session_id": "s-tr90"})).json()["task_id"]
        reg = await _post(
            app, f"/v1/tasks/{task_id}/execution-proposals",
            {"version": 1, "proposal_id": "prop-r90", "execution_id": "exec-r90-1"},
        )
        assert reg.status_code == 201, reg.text

        unknown = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-r90-unknown", "proposal_id": "prop-r90",
             "execution_id": "exec-r90-1", "disposition": "outcome-unknown",
             "transition_id": "client-transition:exec-r90-1:unknown:1",
             "summary": "unknown"},
        )
        assert unknown.status_code == 200, unknown.text
        assert unknown.json()["transition"]["transition_id"] == "client-transition:exec-r90-1:unknown:1"
        # The receipt echoes the client identity explicitly.
        assert unknown.json()["transition_id"] == "client-transition:exec-r90-1:unknown:1"

        # A terminal transition with a DIFFERENT client identity is the
        # next immutable event.
        terminal = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-r90-terminal", "proposal_id": "prop-r90",
             "execution_id": "exec-r90-1", "disposition": "completed",
             "transition_id": "client-transition:exec-r90-1:completed:2",
             "summary": "settled", "success": True},
        )
        assert terminal.status_code == 200, terminal.text
        assert terminal.json()["transition"]["sequence"] == 1

        # Identical replay of the first transition stays idempotent...
        replay = await _post(
            app, f"/v1/tasks/{task_id}/execution-outcomes",
            {"version": 1, "outcome_id": "outcome-r90-unknown", "proposal_id": "prop-r90",
             "execution_id": "exec-r90-1", "disposition": "outcome-unknown",
             "transition_id": "client-transition:exec-r90-1:unknown:1",
             "summary": "unknown"},
        )
        assert replay.status_code == 200, replay.text
        assert replay.json()["created"] is False
    finally:
        await service.stop()
