"""W4.1 — GET /v1/approvals: pending delegate approvals for Aviarchy.

The unified Aviarchy AttentionCenter projects Athena delegate approvals
from this endpoint. The route must return the SAME pending records the
approve endpoint resolves, omit already-resolved approvals, honor an
optional ``?task_id=`` filter, serialize ``created_at`` through
``_serializable`` (datetime-safe), and degrade to an empty list when the
approval port is absent.
"""

from __future__ import annotations

from typing import Any

import httpx
import pytest

from athena.api.app import create_app
from athena.service.service import AthenaService


async def _get(app: Any, path: str) -> Any:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.get(path)


async def _post(app: Any, path: str, body: dict[str, Any]) -> Any:
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.post(path, json=body)


async def _task_id(app: Any, session: str) -> str:
    response = await _post(app, "/v1/tasks", {"prompt": "approval test", "session_id": session})
    assert response.status_code == 202, response.text
    return response.json()["task_id"]


@pytest.mark.asyncio
async def test_list_approvals_returns_pending_records_with_safe_serialization():
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        task_1 = await _task_id(app, "s-appr-1")
        task_2 = await _task_id(app, "s-appr-2")
        approvals = service._store_approvals
        await approvals.create_request(
            task_1,
            "execute",
            metadata={"tool": "sh", "reason": "run echo", "risk": "low"},
        )
        await approvals.create_request(
            task_2,
            "browser",
            metadata={"tool": "navigate", "reason": "open page", "risk": "medium"},
        )
        response = await _get(app, "/v1/approvals")
        assert response.status_code == 200, response.text
        body = response.json()
        records = body["approvals"]
        assert len(records) == 2
        by_task = {rec["task_id"]: rec for rec in records}
        assert by_task[task_1]["approval_id"] is not None
        assert by_task[task_1]["tool"] == "sh"
        assert by_task[task_1]["reason"] == "run echo"
        assert by_task[task_1]["risk"] == "low"
        # created_at must be JSON-serializable (string), never a datetime
        assert isinstance(by_task[task_1]["created_at"], str)

        # Resolved approvals never appear.
        first_id = records[0]["approval_id"]
        await approvals.record_grant(first_id, resolver="test")
        refreshed = (await _get(app, "/v1/approvals")).json()["approvals"]
        assert first_id not in [rec["approval_id"] for rec in refreshed]
        assert len(refreshed) == 1
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_list_approvals_honors_task_id_filter():
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        task_a = await _task_id(app, "s-appr-a")
        task_b = await _task_id(app, "s-appr-b")
        approvals = service._store_approvals
        await approvals.create_request(task_a, "execute", metadata={"tool": "sh"})
        await approvals.create_request(task_b, "execute", metadata={"tool": "sh"})

        filtered = await _get(app, f"/v1/approvals?task_id={task_b}")
        assert filtered.status_code == 200
        records = filtered.json()["approvals"]
        assert len(records) == 1
        assert records[0]["task_id"] == task_b
    finally:
        await service.stop()


@pytest.mark.asyncio
async def test_list_approvals_degrades_to_empty_without_store():
    service = AthenaService.in_memory()
    await service.start()
    try:
        app = create_app(service)
        response = await _get(app, "/v1/approvals")
        assert response.status_code == 200
        assert response.json() == {"approvals": []}
    finally:
        await service.stop()
