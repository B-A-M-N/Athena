"""Precondition checks for a direct execution request.

Split out of :class:`~athena.capabilities.execute.ExecuteCapability` at a real
ownership boundary: the capability owns *running* code; this module owns
whether a request is even eligible to run.

Every check here fails closed by returning a reason rather than raising,
because an unrunnable request is an ordinary capability result the caller must
receive -- not an exception that escapes the dispatch path. The checks are also
ordered cheapest-first, so an obviously bad request never reaches workspace
resolution or timeout parsing.

Two of them are load-bearing beyond simple validation:

* **runtime availability is checked before anything else runs.** A backend that
  advertises a runtime it cannot provide must fail the request, not silently
  substitute a different runtime.
* **timeout is parsed strictly.** A non-numeric or non-positive timeout is
  refused rather than defaulted. Defaulting here would silently drop a
  resource-control bound the caller believed they had set.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["ExecutionPreconditions", "check_execution_preconditions"]


class ExecutionPreconditions:
    """The resolved inputs of a runnable execution request."""

    __slots__ = ("code", "runtime_name", "workspace", "cwd", "timeout")

    def __init__(
        self,
        *,
        code: str,
        runtime_name: str,
        workspace: Any,
        cwd: Any,
        timeout: float | None,
    ) -> None:
        self.code = code
        self.runtime_name = runtime_name
        self.workspace = workspace
        self.cwd = cwd
        self.timeout = timeout


def check_execution_preconditions(
    *,
    args: Mapping[str, Any],
    runtime_readiness: Any,
    workspace: Any,
    resolve_cwd: Any,
    map_runtime: Any,
    languages: frozenset[str],
) -> tuple[ExecutionPreconditions | None, str | None]:
    """Return ``(preconditions, failure_reason)`` for one execute request.

    ``runtime_readiness`` is a callable ``(language) -> dict`` from the
    execution authority.  It must be backend-aware: the capability asks
    the actual execution backend whether the runtime is available, not
    the local host runtime registry (F5).
    """
    language = (args.get("language") or "sh").lower()
    if language not in languages:
        return None, f"unsupported language: {language}"
    code = args.get("code", "")
    runtime_name = map_runtime(language)
    # Request validity precedes runtime preflight: a workspace-less request is
    # invalid regardless of which backend would otherwise be probed.
    if workspace is None:
        return None, "no workspace bound"
    backend = getattr(workspace, "execution_backend", None) or "local"
    readiness = runtime_readiness(backend, runtime_name)
    if not readiness.get("available", False):
        return None, readiness.get("reason") or f"runtime unavailable: {language}"
    try:
        cwd = resolve_cwd(workspace, args.get("cwd"))
    except ValueError as exc:
        return None, str(exc)
    timeout = None
    if args.get("timeout") is not None:
        try:
            timeout_sec = float(args["timeout"])
        except (TypeError, ValueError):
            return None, "timeout must be a number (seconds)"
        if timeout_sec <= 0:
            return None, "timeout must be positive (seconds)"
        timeout = timeout_sec
    return (
        ExecutionPreconditions(
            code=code,
            runtime_name=runtime_name,
            workspace=workspace,
            cwd=cwd,
            timeout=timeout,
        ),
        None,
    )
