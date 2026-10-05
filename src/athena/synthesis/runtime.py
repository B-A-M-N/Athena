"""Parent-side host bridge for generated capability composition.

Generated Python runs in a restricted child process.  It never receives a
dispatcher, filesystem handle, or subprocess handle.  ``GeneratedToolHost``
is the narrow parent-side object that turns a framed child request into the
same canonical capability dispatch used by model calls.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any

from athena.protocol.continuations import SuspendedCall
from athena.protocol.capabilities import (
    CapabilityRequest,
    CapabilityRequestOrigin,
    CapabilityResultStatus,
    DispatchDirectives,
    EffectClass,
)
from athena.protocol.ids import new_id
from athena.execution.process_tree import ProcessKillOutcome, kill_tree_async
from athena.protocol.tasks import CapabilityPolicy, ResourceBudget, WorkspaceSpec
from athena.synthesis.host_bridge import host_frame_response
from athena.synthesis.host_call_log import decode_host_output, record_host_call
from athena.synthesis.runtime_framing import (
    ERROR as _ERROR,
    HOST as _HOST,
    HOST_FRAME,
    RESULT as _RESULT,
    classify_frame,
    decode_error_frame,
)
from athena.synthesis.runtime_start import start_generated_process
from athena.synthesis.runtime_stderr import mark_stderr, read_stderr_since, stderr_text_since
from athena.synthesis.runtime_termination import release_process_handle, terminate_generated_process
from athena.synthesis.host_admission import check_host_call_admission

__all__ = [
    "GeneratedHostError",
    "GeneratedToolHost",
    "PersistentGeneratedSession",
]


class GeneratedHostError(RuntimeError):
    """A governed host call could not be completed for generated code."""

    def __init__(
        self,
        message: str,
        *,
        failure_class: str = "governance_failure",
        recovery_action: str = "inspect_and_revalidate",
        code: str = "generated_host_failure",
    ) -> None:
        super().__init__(message)
        self.failure_class = failure_class
        self.recovery_action = recovery_action
        self.code = code

    def to_record(self) -> dict[str, str]:
        return {
            "code": self.code,
            "failure_class": self.failure_class,
            "recovery_action": self.recovery_action,
            "message": str(self),
        }


class PersistentGeneratedSession:
    """One serialized, sandboxed generated-process session.

    The session owns no Athena authority. It only keeps the generated module
    globals alive between calls; each host request still goes through the
    parent-side :class:`GeneratedToolHost` and canonical dispatcher.
    """

    def __init__(self, argv: list[str], env: dict[str, str], limits=None) -> None:
        self._argv = tuple(argv)
        self._env = dict(env)
        self._limits = limits
        self._process: asyncio.subprocess.Process | None = None
        self._stderr_task: asyncio.Task | None = None
        self._stderr: list[bytes] = []
        self._lock = asyncio.Lock()

    @property
    def closed(self) -> bool:
        return self._process is None

    async def start(self) -> None:
        if self._process is not None:
            return
        self._process, self._stderr_task = await start_generated_process(
            argv=self._argv,
            env=self._env,
            on_stderr=self._read_stderr,
            limits=self._limits,
        )

    async def invoke(
        self,
        payload: str,
        host: "GeneratedToolHost | None",
        *,
        timeout: float,
    ) -> tuple[str, str, int]:
        async with self._lock:
            await self.start()
            process = self._process
            if process is None or process.stdin is None or process.stdout is None:
                return "", "persistent generated runtime is unavailable", 1
            stderr_start = mark_stderr(self._stderr)
            try:
                process.stdin.write((payload + "\n").encode())
                await process.stdin.drain()
                output: list[bytes] = []
                deadline = asyncio.get_running_loop().time() + timeout
                while True:
                    remaining = max(0.01, deadline - asyncio.get_running_loop().time())
                    line = await asyncio.wait_for(
                        process.stdout.readline(),
                        timeout=remaining,
                    )
                    if not line:
                        stderr = self._stderr_text(stderr_start)
                        await self._terminate_unlocked()
                        return (
                            b"".join(output).decode("utf-8", errors="replace"),
                            (stderr or "persistent generated runtime exited"),
                            1,
                        )
                    kind = classify_frame(line)
                    if kind == _HOST:
                        response = await self._host_response(line, host)
                        process.stdin.write((json.dumps(response) + "\n").encode())
                        await process.stdin.drain()
                        continue
                    if kind == _RESULT:
                        output.append(line)
                        return (
                            b"".join(output).decode("utf-8", errors="replace"),
                            self._stderr_text(stderr_start),
                            0,
                        )
                    if kind == _ERROR:
                        error = decode_error_frame(line)
                        return (
                            b"".join(output).decode("utf-8", errors="replace"),
                            error or self._stderr_text(stderr_start) or "generated run failed",
                            1,
                        )
                    output.append(line)
            except (asyncio.TimeoutError, BrokenPipeError, ConnectionError) as exc:
                await self._terminate_unlocked()
                return "", f"persistent generated runtime failed: {exc}", 1
            except asyncio.CancelledError:
                await self._terminate_unlocked()
                raise

    async def close(self) -> ProcessKillOutcome:
        async with self._lock:
            return await self._terminate_unlocked()

    async def _terminate_unlocked(self) -> ProcessKillOutcome:
        outcome, release = await terminate_generated_process(
            self._process,
            timeout=1.0,
            kill_tree=kill_tree_async,
            outcome_type=ProcessKillOutcome,
        )
        if release:
            await release_process_handle(self, outcome)
        return outcome

    async def _host_response(
        self,
        line: bytes,
        host: "GeneratedToolHost | None",
    ) -> dict[str, Any]:
        return await host_frame_response(
            line,
            host,
            host_error=GeneratedHostError,
            host_frame=HOST_FRAME,
        )

    async def _read_stderr(self, stream: asyncio.StreamReader) -> None:
        await read_stderr_since(stream, self._stderr)

    def _stderr_text(self, start: int) -> str:
        return stderr_text_since(self._stderr, start)


@dataclass
class GeneratedToolHost:
    """Mediated host API exposed to one generated-tool invocation.

    The object lives in the parent process.  The child sees only the framed
    request/response protocol implemented by the synthesis runtime.  Every
    call therefore gets a fresh request id and traverses the dispatcher,
    including schema validation, task policy, approvals, RealityGate,
    resource accounting, mutation recording, and events.
    """

    dispatcher: Any
    workspace: WorkspaceSpec
    task_id: str | None
    session_id: str | None = None
    profile: str | None = None
    task_policy: CapabilityPolicy | None = None
    task_budget: ResourceBudget | None = None
    max_calls: int = 32
    call_depth: int = 0
    call_chain: tuple[str, ...] = ()
    max_depth: int = 4
    # ``None`` is the validation/inference mode; a live executor receives the
    # capability set observed during validation. See host_admission.py.
    allowed_capabilities: frozenset[str] | None = None
    inherited_effects: frozenset[EffectClass] = frozenset()
    inherited_capability_id: str | None = None
    _calls: int = 0
    calls: list[dict[str, Any]] = field(default_factory=list)

    async def call(self, capability_id: str, arguments: Any) -> Any:
        """Dispatch one native Athena capability and return its JSON value."""
        check_host_call_admission(
            capability_id=capability_id,
            arguments=arguments,
            allowed_capabilities=self.allowed_capabilities,
            call_depth=self.call_depth,
            max_depth=self.max_depth,
            call_chain=self.call_chain,
            calls_made=self._calls,
            max_calls=self.max_calls,
            error=GeneratedHostError,
        )
        self._calls += 1
        request = CapabilityRequest(
            capability_id=capability_id,
            arguments=arguments,
            task_id=self.task_id,
            session_id=self.session_id,
            call_id=new_id("generated-host"),
            # Generated code is explicitly untrusted protocol input. It is
            # not model-repaired, and native capabilities may use this origin
            # to reject authority reserved for a user/system call.
            origin=CapabilityRequestOrigin.GENERATED,
        )
        try:
            result = await self.dispatcher.dispatch(
                request,
                workspace=self.workspace,
                profile=self.profile,
                task_policy=self.task_policy,
                task_budget=self.task_budget,
                _generated_call_depth=self.call_depth + 1,
                _generated_call_chain=(*self.call_chain, capability_id),
                directives=DispatchDirectives(
                    inherited_effects=self.inherited_effects,
                    inherited_capability_id=self.inherited_capability_id,
                ),
            )
        except Exception as exc:  # rationale: child boundary returns a failed call
            record_host_call(
                self,
                capability_id=capability_id,
                arguments=arguments,
                status=CapabilityResultStatus.FAILED.value,
                error=str(exc),
            )
            raise GeneratedHostError(f"host call {capability_id!r} raised: {exc}") from exc
        if isinstance(result, SuspendedCall):
            record_host_call(
                self, capability_id=capability_id, arguments=arguments, status="suspended"
            )
            raise GeneratedHostError(
                "host call requires approval and cannot suspend generated execution"
            )
        if result.status is not CapabilityResultStatus.OK:
            record_host_call(
                self,
                capability_id=capability_id,
                arguments=arguments,
                status=result.status.value,
                error=result.error or "unknown error",
            )
            raise GeneratedHostError(
                f"host call {capability_id!r} failed: {result.error or 'unknown error'}"
            )
        record_host_call(
            self,
            capability_id=capability_id,
            arguments=arguments,
            status=result.status.value,
            metadata=dict(result.metadata or {}),
        )
        return decode_host_output(result.output)
