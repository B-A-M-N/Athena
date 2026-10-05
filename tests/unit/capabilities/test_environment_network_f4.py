"""F4: network ss observation failures must return FAILED, not OK."""

from __future__ import annotations


import pytest

from athena.capabilities.environment import NetworkCapability
from athena.capabilities import environment as _facade
from athena.protocol.capabilities import CapabilityRequest, CapabilityResultStatus, InvocationContext
from athena.protocol.tasks import WorkspaceSpec


def _request(op, call_id="call-f4"):
    return CapabilityRequest(
        capability_id="network", task_id="task-f4", call_id=call_id,
        arguments={"operation": op},
    )


async def _invoke(op, call_id="call-f4"):
    capability = NetworkCapability()
    return await capability.invoke(
        _request(op, call_id),
        context=InvocationContext(workspace=WorkspaceSpec(id="ws", root="/tmp")),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("op", ["listeners", "connections"])
async def test_ss_command_failure_returns_failed(op, monkeypatch):
    """Nonzero rc must produce FAILED, not an OK result with error text as output."""
    def fake_run(cmd, **kwargs):
        return (1, "", "command not found: ss")

    monkeypatch.setattr(_facade, "_run", fake_run)
    result = await _invoke(op)
    assert result.status is CapabilityResultStatus.FAILED
    assert "network observation failed" in (result.error or "")


@pytest.mark.asyncio
@pytest.mark.parametrize("op", ["listeners", "connections"])
async def test_ss_command_success_empty_output_returns_ok(op, monkeypatch):
    """rc == 0 with empty output is a successful empty observation."""
    def fake_run(cmd, **kwargs):
        return (0, "", "")

    monkeypatch.setattr(_facade, "_run", fake_run)
    result = await _invoke(op)
    assert result.status is CapabilityResultStatus.OK
    assert result.output == ""


@pytest.mark.asyncio
@pytest.mark.parametrize("op", ["listeners", "connections"])
async def test_ss_normal_rows_return_ok(op, monkeypatch):
    """Successful ss with rows is a successful observation."""
    rows = "tcp\tLISTEN\t0\t128\t0.0.0.0:22\n"
    def fake_run(cmd, **kwargs):
        return (0, rows, "")
    from athena.capabilities import environment as _facade
    monkeypatch.setattr(_facade, "_run", fake_run)
    result = await _invoke(op)
    assert result.status is CapabilityResultStatus.OK
    assert "LISTEN" in result.output

