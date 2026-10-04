"""BaseRuntime — common scaffolding for execution runtimes.

A runtime maps a name to a computation backend and bridges blocking subprocess
I/O into the async ``execute`` stream required by the ``Runtime`` protocol.

Contract (canonical signature, per protocol/execution.py ``Runtime``):

    async def execute(self, request, execution_id) -> AsyncIterator[ExecutionEvent]

``BaseRuntime`` provides:

* one persistent session per ``task_id`` (task-scoped persistent state,
  BHV-058; closing on task cancellation);
* an interrupt registry mapping execution_id -> owning session;
* ``_bridge``: a generic adapter that runs a blocking generator in a worker
  thread and re-yields its ``ExecutionEvent`` items as an async stream, keeping
  the event loop responsive.

Subclasses implement the runtime-specific sync generator (typically
``_run(session, request, execution_id)``) together with the process/session
lifecycle. Runtimes MUST route their process management through
``athena.execution.process_tree`` so cancellation can wipe the owned tree.
"""

from __future__ import annotations

import abc
import asyncio
import inspect
import os
import queue as thread_queue
import threading
from typing import Any, AsyncIterator, Mapping, cast

from athena.concurrency import ReferenceCountedKeyedLocks
from athena.protocol.execution import (
    ExecutionEvent,
    ExecutionRequest,
)
from athena.protocol.tasks import NetworkPolicy
from athena.execution.process_ownership import process_start_identity
from athena.execution.runtimes.session_identity import (
    adopt_or_create_session,
    request_matches_session,
)

__all__ = ["BaseRuntime"]


class BaseRuntime(metaclass=abc.ABCMeta):
    """Abstract base for persistent, process-backed runtimes."""

    name: str = ""  # required: unique runtime name
    supports_resource_limits: bool = os.name != "nt"
    aliases: tuple[str, ...] = ()
    persistence: str = "persistent"

    def __init__(self) -> None:
        self._sessions: dict[str, Any] = {}
        self._session_tasks: dict[str, str] = {}
        # execution_id -> session id (interrupt registry, BHV-061 ownership).
        self._exec_owner: dict[str, str] = {}
        # Serialize one session at a time; the keyed lock is released after each execution.
        self._session_locks = ReferenceCountedKeyedLocks()

    # ------------------------------------------------------------------ #
    # Concrete session bookkeeping (shared scaffolding)
    # ------------------------------------------------------------------ #
    def _register_session(self, runtime_session_id: str, session: Any, *, task_id: str) -> None:
        self._sessions[runtime_session_id] = session
        self._session_tasks[runtime_session_id] = task_id

    def _session_for(self, runtime_session_id: str) -> Any:
        return self._sessions[runtime_session_id]

    def process_identity(self, session_id: str) -> tuple[int, str] | None:
        """Return ``(pid, start_identity)`` for a live runtime process."""
        session = self._sessions.get(session_id)
        process = getattr(session, "process", None)
        if process is None or not hasattr(process, "pid") or not hasattr(process, "poll"):
            return None
        identity = process_start_identity(process.pid)
        if identity is None or process.poll() is not None:
            return None
        return (process.pid, identity)

    def owns_process(
        self,
        session_id: str,
        pid: int,
        start_identity: str | None = None,
    ) -> bool:
        """Return whether this runtime owns a live process for the session."""
        owned = self.process_identity(session_id)
        if owned is None:
            return False
        owned_pid, owned_identity = owned
        if owned_pid != pid:
            return False
        return start_identity is None or owned_identity == str(start_identity)

    def _adopt_or_create(self, request: ExecutionRequest) -> tuple[str, Any]:
        return adopt_or_create_session(
            self,
            request,
            make_session_for_request=self._make_session_for_request,
            register_session=self._register_session,
            sessions=self._sessions,
            session_tasks=self._session_tasks,
        )

    def _make_session_for_request(self, request: ExecutionRequest) -> Any:
        """Create a session while remaining compatible with small test runtimes."""
        kwargs: dict[str, Any] = {
            "env": request.env or None,
            "cwd": request.cwd,
            "sandbox_root": request.workspace_root,
            "network_policy": (
                request.network_policy.value if request.network_policy is not None else None
            ),
            "writable_paths": request.writable_paths,
            "read_only_paths": request.read_only_paths,
            "toolchain_paths": request.toolchain_paths,
            "writable_toolchain_paths": request.writable_toolchain_paths,
            "resource_limits": request.resource_limits,
        }
        return self._make_session_compatible(kwargs)

    def _make_session_compatible(self, kwargs: dict[str, Any]) -> Any:
        """Call runtime session factories across old and new runtime shapes."""
        try:
            params = inspect.signature(self._make_session).parameters
            kwargs = {key: value for key, value in kwargs.items() if key in params}
        except (TypeError, ValueError):
            pass
        return self._make_session(**kwargs)

    def _request_matches_session(self, request: ExecutionRequest, session: Any) -> bool:
        return request_matches_session(request, session)

    # ------------------------------------------------------------------ #
    # Runtime protocol (async)
    # ------------------------------------------------------------------ #
    async def create_session(
        self,
        *,
        task_id: str,
        backend: str = "local",
        cwd: str | None = None,
        env: Mapping[str, str] | None = None,  # noqa: N802
        workspace_root: str | None = None,
        network_policy: NetworkPolicy | str | None = None,
        resource_limits=None,
        writable_paths: tuple[str, ...] | None = None,
        read_only_paths: tuple[str, ...] = (),
    ) -> str:
        runtime_session_id = f"{self.name}_{task_id}"
        existing = self._sessions.get(runtime_session_id)
        if existing is not None:
            if self._session_tasks.get(runtime_session_id) != task_id:
                raise PermissionError(
                    f"runtime session {runtime_session_id} has an ownership mismatch"
                )
            request = ExecutionRequest(
                runtime=self.name,
                source="",
                task_id=task_id,
                workspace_id="",
                cwd=cwd,
                env=env or {},
                workspace_root=workspace_root,
                network_policy=(
                    NetworkPolicy(network_policy) if network_policy is not None else None
                ),
                resource_limits=resource_limits,
                writable_paths=writable_paths,
                read_only_paths=read_only_paths,
            )
            if not self._request_matches_session(request, existing):
                raise PermissionError(
                    f"security-sensitive identity of runtime session {runtime_session_id} "
                    "cannot be changed"
                )
            return runtime_session_id
        self._register_session(
            runtime_session_id,
            self._make_session_compatible(
                {
                    "env": env,
                    "cwd": cwd,
                    "sandbox_root": workspace_root,
                    "network_policy": network_policy,
                    "resource_limits": resource_limits,
                    "writable_paths": writable_paths,
                    "read_only_paths": read_only_paths,
                }
            ),
            task_id=task_id,
        )
        return runtime_session_id

    async def execute(
        self, request: ExecutionRequest, execution_id: str
    ) -> AsyncIterator[ExecutionEvent]:
        """Default async-gen bridge over the blocking ``_run`` generator."""
        sid, session = self._adopt_or_create(request)
        self._exec_owner[execution_id] = sid
        reported = False
        try:
            async with self._session_locks.lock(sid):
                gen = self._run(session, request, execution_id)
                async for event in self._bridge_sync_generator(gen):
                    if not reported:
                        reported = True
                        metadata = dict(event.metadata or {})
                        metadata["runtime_session_id"] = sid
                        yield ExecutionEvent(
                            type=event.type,
                            execution_id=event.execution_id,
                            data=event.data,
                            exit_status=event.exit_status,
                            exit_code=event.exit_code,
                            duration_ms=event.duration_ms,
                            metadata=metadata,
                        )
                        continue
                    yield event
        finally:
            self._exec_owner.pop(execution_id, None)

    @abc.abstractmethod
    def _make_session(
        self,
        *,
        env: Mapping[str, str] | None = None,
        cwd: str | None = None,
        sandbox_root: str | None = None,
        network_policy: str | None = None,
        writable_paths: tuple[str, ...] | None = None,
        read_only_paths: tuple[str, ...] = (),
    ) -> Any: ...

    @abc.abstractmethod
    def _run(self, session: Any, request: ExecutionRequest, execution_id: str) -> Any: ...

    # -- interrupt / close -------------------------------------------------- #
    async def interrupt(self, execution_id: str) -> None:
        session = self._resolve_by_execution(execution_id)
        if session is not None:
            self._interrupt_session(session)

    async def reset(self, runtime_session_id: str) -> None:
        await self.close(runtime_session_id)

    async def close(self, runtime_session_id: str) -> None:
        session = self._sessions.pop(runtime_session_id, None)
        self._session_tasks.pop(runtime_session_id, None)
        if session is not None:
            self._close_session(session)

    async def close_all(self) -> None:
        for sid in list(self._sessions):
            await self.close(sid)

    # -- synchronous overridables (called from close()/interrupt()) ---------- #
    def _close_session(self, session: Any) -> None:
        """Synchronously tear down a session's process tree.

        The kill outcome is forwarded via ``_on_session_kill_outcome`` so a
        tree that could not be proven dead reaches the structured shutdown
        evidence instead of hiding inside a best-effort close (P1-11).
        """
        close = getattr(session, "close", None) or getattr(session, "terminate", None)
        if close is not None:
            outcome = close()
            self._on_session_kill_outcome(session, outcome)

    def _on_session_kill_outcome(self, session: Any, outcome: Any) -> None:
        """Hook for kill outcomes from ``_close_session``; default ignores."""
        return None

    def _interrupt_session(self, session: Any) -> None:
        interrupt = getattr(session, "interrupt", None)
        if interrupt is not None:
            interrupt()

    # ------------------------------------------------------------------ #
    # Internal resolution helpers
    # ------------------------------------------------------------------ #
    def _resolve_by_execution(self, execution_id: str) -> Any:
        sid = self._exec_owner.get(execution_id)
        return self._sessions.get(sid) if sid else None

    # -- async bridging helper ------------------------------------------- #
    @staticmethod
    async def _bridge_sync_generator(gen: Any) -> AsyncIterator[ExecutionEvent]:
        """Yield items from a sync generator ``gen`` on the event loop by
        running it in a worker thread and bridging over an asyncio.Queue."""
        if inspect.isasyncgen(gen):
            async for event in gen:
                # ``gen`` is intentionally accepted as ``Any`` because runtime
                # implementations expose different generator types.  Keep the
                # public bridge typed at the protocol boundary.
                yield cast(ExecutionEvent, event)
            return

        queue: thread_queue.Queue = thread_queue.Queue()
        done = threading.Event()

        def _runner() -> None:
            try:
                for item in gen:
                    queue.put(("item", item))
            except BaseException as exc:  # broad-exception: bridge worker failures to async side
                queue.put(("error", exc))
            finally:
                done.set()
                queue.put(("done", None))

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        while True:
            try:
                kind, value = queue.get_nowait()
            except thread_queue.Empty:
                if done.is_set():
                    break
                await asyncio.sleep(0.01)
                continue
            if kind == "item":
                yield value
            elif kind == "error":
                raise value
            else:
                break
        # The generator has signalled completion. A short join makes thread
        # ownership explicit without ever blocking the event loop on runtime
        # I/O. The thread is daemonized as a final safety net for a broken
        # third-party runtime.
        thread.join(timeout=0)
