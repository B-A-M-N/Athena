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

import base64
import hashlib
import json
import os
from dataclasses import asdict, replace
from datetime import timedelta
from typing import Any, Mapping


# `_HostSession` and `_event_record` stay owned by runtime_host; they are the
# wire record shapes, and this module only projects them.
from athena.protocol.execution import (
    ExecutionEvent,
    ExecutionEventType,
    ExecutionExitStatus,
    ExecutionRequest,
)
from athena.protocol.tasks import NetworkPolicy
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


def _event_from_record(value: Mapping[str, Any]) -> ExecutionEvent:
    status = ExecutionExitStatus(str(value["exit_status"])) if value.get("exit_status") else None
    return ExecutionEvent(
        type=ExecutionEventType(str(value["type"])),
        execution_id=str(value.get("execution_id") or ""),
        data=value.get("data"),
        exit_status=status,
        exit_code=value.get("exit_code"),
        duration_ms=value.get("duration_ms"),
        metadata=dict(value.get("metadata") or {}),
    )


def _request_record(request: ExecutionRequest) -> dict[str, Any]:
    value = asdict(request)
    value["persistence"] = request.persistence.value
    value["network_policy"] = request.network_policy.value if request.network_policy is not None else None
    value["timeout"] = request.timeout.total_seconds() if request.timeout is not None else None
    value["stdin"] = base64.b64encode(request.stdin).decode() if request.stdin is not None else None
    value["resource_limits"] = asdict(request.resource_limits) if request.resource_limits else None
    return value


def _derived_session_id(request: ExecutionRequest) -> str:
    """Deterministic per-(task, runtime, scope, environment) session identity."""
    scope = str(request.metadata.get("__runtime_session_scope") or "")
    identity = json.dumps(
        {
            "task_id": request.task_id,
            "runtime": request.runtime,
            "scope": scope,
            "cwd": request.cwd,
            "workspace_root": request.workspace_root,
            "env": dict(request.env),
            "network_policy": getattr(request.network_policy, "value", request.network_policy),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12]
    return f"local-host:{request.task_id}:{request.runtime}:{digest}"

def _token_fingerprint(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()

def _response_or_error(response: Mapping[str, Any]) -> dict[str, Any]:
    if response.get("kind") == "error":
        raise RuntimeError(str(response.get("error") or "runtime host error"))
    return dict(response)

def _enriched_event(value: Mapping[str, Any], *, session_id: str, backend: str) -> ExecutionEvent:
    event = _event_from_record(value)
    return replace(
        event,
        metadata={
            **dict(event.metadata or {}),
            "runtime_session_id": session_id,
            "backend": backend,
        },
    )

def _verify_reattach_identity(
    record: Mapping[str, Any], metadata: Mapping[str, Any], described: Mapping[str, Any]
) -> None:
    """Prove a reattached session matches its durable record field-for-field."""
    checks = (
        ("runtime", "runtime identity proof failed"),
        ("task_id", "runtime task ownership proof failed"),
        ("process_identity", "runtime process identity proof failed"),
        ("start_identity", "runtime start identity proof failed"),
        ("network_policy", "runtime network policy proof failed"),
        ("workspace_identity", "runtime workspace identity proof failed"),
    )
    for field, failure in checks:
        raw = record.get(field) or metadata.get(field)
        if raw and str(described.get(field)) != str(raw):
            raise RuntimeError(failure)


def _decode_request(value: Mapping[str, Any]) -> ExecutionRequest:
    from datetime import timedelta
    from athena.protocol.execution import ExecutionLimits, RuntimePersistence
    from athena.protocol.tasks import NetworkPolicy

    return ExecutionRequest(
        runtime=str(value["runtime"]),
        source=str(value.get("source") or ""),
        task_id=str(value["task_id"]),
        workspace_id=str(value.get("workspace_id") or ""),
        backend=str(value.get("backend") or "local"),
        runtime_session_id=value.get("runtime_session_id"),
        persistence=RuntimePersistence(str(value.get("persistence") or "ephemeral")),
        cwd=value.get("cwd"),
        env=dict(value.get("env") or {}),
        stdin=(base64.b64decode(value["stdin"]) if value.get("stdin") else None),
        timeout=(timedelta(seconds=float(value["timeout"])) if value.get("timeout") else None),
        network_policy=(
            NetworkPolicy(str(value["network_policy"])) if value.get("network_policy") else None
        ),
        workspace_root=value.get("workspace_root"),
        writable_paths=tuple(value["writable_paths"])
        if value.get("writable_paths") is not None
        else None,
        read_only_paths=tuple(value.get("read_only_paths") or ()),
        toolchain_paths=tuple(value.get("toolchain_paths") or ()),
        writable_toolchain_paths=tuple(value.get("writable_toolchain_paths") or ()),
        resource_limits=(
            ExecutionLimits(**value["resource_limits"]) if value.get("resource_limits") else None
        ),
        metadata=dict(value.get("metadata") or {}),
    )
