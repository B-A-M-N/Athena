"""Wire record shapes for the local runtime host.

Split out of :mod:`athena.execution.runtime_host` at a real ownership boundary:
runtime_host owns the socket loop, the session table, and the supervisor; this
module owns the serializable shapes that cross the socket.

These are the *wire* records, deliberately separate from the live session
objects. A session's live fields (runtime handle, underlying id) are host
internals; what a client may see is a projection. Keeping the projections here
means the set of facts that can leave the host is enumerable in one place.

``HostSession`` is frozen because the session's identity -- its cwd,
environment, workspace root, network policy, and resource limits -- is fixed
at creation and enforced on every later execute. Mutability here would let a
session drift away from the contract it was admitted under.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from athena.protocol.execution import ExecutionEvent

__all__ = ["HostSession", "event_record"]


@dataclass(frozen=True)
class HostSession:
    runtime: Any
    underlying_id: str
    runtime_name: str
    task_id: str
    cwd: str | None
    env: Mapping[str, str]
    workspace_root: str | None
    network_policy: str | None
    resource_limits: Mapping[str, Any] | None


def event_record(event: ExecutionEvent) -> dict[str, Any]:
    return {
        "type": event.type.value,
        "execution_id": event.execution_id,
        "data": event.data,
        "exit_status": event.exit_status.value if event.exit_status else None,
        "exit_code": event.exit_code,
        "duration_ms": event.duration_ms,
        "metadata": dict(event.metadata or {}),
    }
