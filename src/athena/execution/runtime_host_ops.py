"""Operation dispatch for the local runtime host socket.

Split out of :class:`~athena.execution.runtime_host._RuntimeHost` at a real
ownership boundary: the host owns the socket loop and the session table; this
module owns what each protocol operation actually does.

The immutability checks in :func:`execute_in_session` are the reason this is
worth isolating. A runtime session is created once with a fixed cwd,
environment, workspace identity, network policy, and resource limits. Every
later execute must match all of them, because a session that could be
re-pointed at a different workspace or a laxer network policy mid-flight would
make the session's earlier verification meaningless.

``describe`` deliberately reports process identity (``pid`` plus
``start_identity``) rather than just a pid: a reused pid is not the same
process, and reattaching to the wrong one would be silent corruption.
"""

from __future__ import annotations

import json
import os
from dataclasses import asdict, replace
from typing import Any, Mapping


# `_HostSession` and `_event_record` stay owned by runtime_host; they are the
# wire record shapes, and this module only projects them.
from athena.execution.runtime_host_records import event_record, HostSession

__all__ = ["dispatch_operation"]


async def dispatch_operation(
    host: Any,
    request: Mapping[str, Any],
    writer: Any,
) -> dict[str, Any] | None:
    """Route one wire request to its operation handler."""
    operation = str(request.get("op") or "")
    if operation == "create":
        return await _create(host, request)
    if operation == "ping":
        return {
            "kind": "response",
            "ready": True,
            "pid": os.getpid(),
            "sessions": len(host.sessions),
        }
    if operation == "shutdown":
        host._stop_event.set()
        return {"kind": "response", "stopping": True}
    if operation == "describe":
        return _describe(host, request)
    if operation == "close":
        record = host._session(str(request["session_id"]), request.get("task_id"))
        await record.runtime.close(record.underlying_id)
        host.sessions.pop(str(request["session_id"]), None)
        return {"kind": "response", "closed": True}
    if operation == "interrupt":
        record = host._session(str(request["session_id"]), request.get("task_id"))
        await record.runtime.interrupt(str(request["execution_id"]))
        return {"kind": "response", "interrupted": True}
    if operation == "execute":
        return await execute_in_session(host, request, writer)
    raise ValueError(f"unknown runtime host operation: {operation}")


async def _create(host: Any, request: Mapping[str, Any]) -> dict[str, Any]:
    runtime_name = str(request.get("runtime") or "")
    runtime = host.runtimes.get(runtime_name)
    if runtime is None:
        raise ValueError(f"runtime unavailable: {runtime_name}")
    session_id = str(request.get("session_id") or "")
    if not session_id or session_id in host.sessions:
        raise ValueError("runtime session id is already owned")
    underlying = await runtime.create_session(
        task_id=str(request["task_id"]),
        backend="local",
        cwd=request.get("cwd"),
        env=dict(request.get("env") or {}),
        workspace_root=request.get("workspace_root"),
        network_policy=request.get("network_policy"),
        resource_limits=(
            host._decode_request(request).resource_limits
            if request.get("resource_limits")
            else None
        ),
    )
    host.sessions[session_id] = HostSession(
        runtime=runtime,
        underlying_id=str(underlying),
        runtime_name=runtime_name,
        task_id=str(request.get("task_id") or ""),
        cwd=request.get("cwd"),
        env=dict(request.get("env") or {}),
        workspace_root=request.get("workspace_root"),
        network_policy=request.get("network_policy"),
        resource_limits=dict(request.get("resource_limits") or {}) or None,
    )
    return {"kind": "response", "session_id": session_id}


def _describe(host: Any, request: Mapping[str, Any]) -> dict[str, Any]:
    record = host._session(str(request["session_id"]), request.get("task_id"))
    identity = None
    identity_fn = getattr(record.runtime, "process_identity", None)
    if callable(identity_fn):
        try:
            identity = identity_fn(record.underlying_id)
        except Exception:  # rationale: describe must not fail because identity probing hit a closed session
            identity = None
    pid = identity[0] if identity is not None else None
    start_identity = identity[1] if identity is not None else None
    return {
        "kind": "response",
        "session_id": str(request["session_id"]),
        "runtime": record.runtime_name,
        "task_id": record.task_id,
        "cwd": record.cwd,
        "workspace_identity": record.workspace_root,
        "network_policy": record.network_policy,
        "pid": pid,
        "start_identity": start_identity,
        "process_identity": f"{pid}:{start_identity}" if pid else None,
    }


async def execute_in_session(
    host: Any,
    request: Mapping[str, Any],
    writer: Any,
) -> dict[str, Any]:
    """Run one execution inside an existing session, refusing any identity change."""
    session_id = str(request["session_id"])
    wire_request = host._decode_request(dict(request["request"]))
    record = host._session(session_id, wire_request.task_id)
    if wire_request.runtime != record.runtime_name:
        raise PermissionError("runtime identity cannot be changed for an existing session")
    if wire_request.cwd is not None and wire_request.cwd != record.cwd:
        raise PermissionError("working directory cannot be changed for an existing session")
    if wire_request.env and dict(wire_request.env) != dict(record.env):
        raise PermissionError("environment cannot be changed for an existing session")
    if wire_request.workspace_root is not None and wire_request.workspace_root != record.workspace_root:
        raise PermissionError("workspace identity cannot be changed for an existing session")
    requested_network = getattr(wire_request.network_policy, "value", wire_request.network_policy)
    if requested_network is not None and requested_network != record.network_policy:
        raise PermissionError("network policy cannot be changed for an existing session")
    requested_limits = asdict(wire_request.resource_limits) if wire_request.resource_limits else None
    if requested_limits is not None and requested_limits != record.resource_limits:
        raise PermissionError("resource limits cannot be changed for an existing session")
    runtime, underlying = record.runtime, record.underlying_id
    wire_request = replace(wire_request, runtime_session_id=underlying, backend="local")
    async for event in runtime.execute(wire_request, str(request["execution_id"])):
        writer.write((json.dumps({"kind": "event", "event": event_record(event)}) + "\n").encode())
        await writer.drain()
    return {"kind": "done"}
