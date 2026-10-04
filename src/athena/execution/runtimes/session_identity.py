"""Runtime session identity: adoption, creation, and change refusal.

Split out of :class:`~athena.execution.runtimes.base.BaseRuntime` at a real
ownership boundary, and the boundary is a security one.

A runtime session is created once with a fixed identity -- working directory,
environment, workspace root, network policy, path grants, toolchain paths, and
resource limits -- and that identity may never change. Everything here exists
to enforce it:

* an explicitly named session must exist and belong to the requesting task;
* a request whose identity fields disagree with the live session is **refused**,
  never reconciled. Silently re-pointing a session at a different workspace or
  a laxer network policy would invalidate whatever that session already proved;
* environment comparison is *subset* semantics -- a request may add variables
  the session does not yet have, but may not remove or change existing ones;
* workspace roots are compared after ``realpath`` so two spellings of the same
  directory are not treated as different identities.

When no session is named, one is adopted from the task-scoped slot if its
identity still matches, and otherwise a fresh session is created and tracked
under its own id so it is still closed on task cancellation.
"""

from __future__ import annotations

import os
from typing import Any

from athena.protocol.execution import ExecutionRequest

__all__ = ["adopt_or_create_session", "request_matches_session"]


def request_matches_session(request: ExecutionRequest, session: Any) -> bool:
    """True when every security-sensitive field still matches the session."""
    if request.cwd is not None and getattr(session, "cwd", None) != request.cwd:
        return False
    if request.env:
        session_env = getattr(session, "env", {}) or {}
        merged = dict(session_env)
        merged.update(request.env)
        if merged != session_env:
            return False
    if request.workspace_root is not None:
        requested_root = os.path.realpath(os.path.abspath(request.workspace_root))
        session_root = getattr(session, "sandbox_root", None)
        if (
            session_root is None
            or os.path.realpath(os.path.abspath(session_root)) != requested_root
        ):
            return False
    if request.network_policy is not None:
        requested_network = getattr(request.network_policy, "value", request.network_policy)
        if getattr(session, "network_policy", None) != requested_network:
            return False
    if request.writable_paths != getattr(session, "writable_paths", None):
        return False
    if tuple(request.read_only_paths) != tuple(getattr(session, "read_only_paths", ()) or ()):
        return False
    if tuple(request.toolchain_paths) != tuple(getattr(session, "toolchain_paths", ()) or ()):
        return False
    if tuple(request.writable_toolchain_paths) != tuple(
        getattr(session, "writable_toolchain_paths", ()) or ()
    ):
        return False
    if request.resource_limits != getattr(session, "resource_limits", None):
        return False
    return True


def adopt_or_create_session(
    runtime: Any,
    request: ExecutionRequest,
    *,
    make_session_for_request: Any,
    register_session: Any,
    sessions: dict[str, Any],
    session_tasks: dict[str, str],
) -> tuple[str, Any]:
    """Return ``(session_id, session)``, creating a task-scoped one if needed."""
    sid = request.runtime_session_id
    if sid:
        session = sessions.get(sid)
        if session is None:
            raise PermissionError(f"unknown runtime session {sid}")
        if session_tasks.get(sid) != request.task_id:
            raise PermissionError(
                f"runtime session {sid} belongs to task "
                f"{session_tasks.get(sid)}, not {request.task_id}"
            )
        if not request_matches_session(request, session):
            raise PermissionError(
                f"security-sensitive identity of runtime session {sid} cannot be changed"
            )
        return sid, session
    scope = str(request.metadata.get("__runtime_session_scope") or "")
    existing_sid = (
        f"{runtime.name}_{scope}:{request.task_id}" if scope else f"{runtime.name}_{request.task_id}"
    )
    if existing_sid in sessions:
        existing = sessions[existing_sid]
        if request_matches_session(request, existing):
            return existing_sid, existing
        raise PermissionError(
            f"security-sensitive identity of runtime session {existing_sid} cannot be changed"
        )
    runtime_session_id = existing_sid
    register_session(
        runtime_session_id,
        make_session_for_request(request),
        task_id=request.task_id,
    )
    return runtime_session_id, sessions[runtime_session_id]
