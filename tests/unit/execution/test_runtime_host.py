from __future__ import annotations

import errno

import pytest

from athena.execution.runtime_host import LocalRuntimeSupervisor, SupervisedLocalBackend
from athena.protocol.execution import ExecutionEventType, ExecutionRequest


async def _run(backend, request):
    return [event async for event in backend.execute(request)]


async def test_local_runtime_host_executes_and_reattaches(tmp_path):
    # The managed test runner may launch the detached host under its isolated
    # user; keep the parent traversal directory reachable while the socket
    # and token themselves remain private to the host directory.
    tmp_path.chmod(0o755)
    first = SupervisedLocalBackend(LocalRuntimeSupervisor(str(tmp_path / "host")))
    try:
        session_id = await first.create_session(
            task_id="task-1",
            runtime="python",
            workspace_root=str(tmp_path),
        )
    except (OSError, RuntimeError) as exc:
        if getattr(exc, "errno", None) == errno.EPERM or "Operation not permitted" in str(exc):
            await first.supervisor.stop()
            pytest.skip("managed sandbox disallows detached Unix-socket hosts")
        raise
    initial = await _run(
        first,
        ExecutionRequest(
            runtime="python",
            source="value = 41",
            task_id="task-1",
            workspace_id="root",
            runtime_session_id=session_id,
            workspace_root=str(tmp_path),
            metadata={"__execution_id": "exec-1"},
        ),
    )
    assert initial[-1].type is ExecutionEventType.EXITED

    identity = dict(await first.describe_session(session_id))
    second = SupervisedLocalBackend(LocalRuntimeSupervisor(str(tmp_path / "host")))
    assert (
        await second.reattach_session(
            {
                "id": session_id,
                "task_id": "task-1",
                "runtime": "python",
                "start_identity": identity["start_identity"],
                "process_identity": identity["process_identity"],
                "workspace_identity": identity["workspace_identity"],
                "metadata": {
                    "host_socket": identity["host_socket"],
                    "host_token_fingerprint": identity["host_token_fingerprint"],
                },
            }
        )
        == session_id
    )

    resumed = await _run(
        second,
        ExecutionRequest(
            runtime="python",
            source="print(value + 1)",
            task_id="task-1",
            workspace_id="root",
            runtime_session_id=session_id,
            workspace_root=str(tmp_path),
            metadata={"__execution_id": "exec-2"},
        ),
    )
    assert any(
        event.type is ExecutionEventType.STDOUT and "42" in (event.data or "") for event in resumed
    )
    await second.shutdown()
    await first.supervisor.stop()


async def test_local_runtime_host_rejects_cross_task_execution_and_reattach(tmp_path):
    tmp_path.chmod(0o755)
    backend = SupervisedLocalBackend(LocalRuntimeSupervisor(str(tmp_path / "host")))
    try:
        session_id = await backend.create_session(
            task_id="owner",
            runtime="python",
            workspace_root=str(tmp_path),
        )
    except (OSError, RuntimeError) as exc:
        if getattr(exc, "errno", None) == errno.EPERM or "Operation not permitted" in str(exc):
            await backend.supervisor.stop()
            pytest.skip("managed sandbox disallows detached Unix-socket hosts")
        raise

    with pytest.raises(RuntimeError, match="belongs to task owner"):
        await _run(
            backend,
            ExecutionRequest(
                runtime="python",
                source="print('must not run')",
                task_id="different-task",
                workspace_id="root",
                runtime_session_id=session_id,
                workspace_root=str(tmp_path),
                metadata={"__execution_id": "cross-task"},
            ),
        )

    identity = dict(await backend.describe_session(session_id))
    with pytest.raises(RuntimeError, match="runtime task ownership proof failed"):
        await backend.reattach_session(
            {
                "id": session_id,
                "task_id": "different-task",
                "runtime": "python",
                "start_identity": identity["start_identity"],
                "process_identity": identity["process_identity"],
                "workspace_identity": identity["workspace_identity"],
                "metadata": {
                    "host_socket": identity["host_socket"],
                    "host_token_fingerprint": identity["host_token_fingerprint"],
                },
            }
        )
    await backend.shutdown()
    await backend.supervisor.stop()


async def test_runtime_host_exits_when_socket_removed(tmp_path):
    """P0-7: the orphan-leak root cause. A host whose Unix socket is
    unlinked (its supervisor died) must exit by itself within a few
    watchdog ticks — never linger as an unparented process."""
    import asyncio
    import os
    import sys
    from pathlib import Path

    tmp_path.chmod(0o755)
    host_dir = tmp_path / "watchdog"
    socket_path = host_dir / "runtime-host.sock"
    token_file = host_dir / "runtime-host.token"
    token = "t" * 48
    host_dir.mkdir(parents=True, exist_ok=True)
    token_file.write_text(token, encoding="utf-8")
    os.chmod(token_file, 0o600)

    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "athena.execution.runtime_host",
        "--socket",
        str(socket_path),
        "--token-file",
        str(token_file),
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        for _ in range(100):
            if socket_path.exists():
                break
            await asyncio.sleep(0.1)
        assert socket_path.exists(), "the runtime host never created its socket"

        # The orphan trigger: the socket disappears (supervisor teardown).
        socket_path.unlink()

        try:
            await asyncio.wait_for(process.wait(), timeout=5.0)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
            pytest.fail("the runtime host survived its socket being removed (orphan leak)")
    finally:
        if process.returncode is None:
            process.terminate()
            await process.wait()
