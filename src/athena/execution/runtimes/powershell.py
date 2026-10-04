"""PowerShell runtime (secondary, BUILDSPEC 46 "strongly recommended").

Registers the ``powershell`` runtime name. On POSIX hosts where PowerShell
Core (pwsh) is unavailable the runtime reports availability as False so the
model never sees a runtime that doesn't exist.
"""

from __future__ import annotations

import queue
import secrets
import shutil
import subprocess
import threading
import time
import traceback

from athena.execution.process_tree import interrupt_group, kill_tree, spawn_owned
from athena.execution.runtimes.base import BaseRuntime
from athena.execution.runtimes.shell import (
    detect_end_of_execution,
    strip_active_line,
    _parse_marker_exit_code,
)
from athena.protocol.execution import (
    ExecutionEvent,
    ExecutionEventType,
    ExecutionExitStatus,
)
from athena.execution.runtimes.worker_payload import write_worker_payload
from athena.execution.runtimes.sentinel_frames import DONE_FLAG, PROCESS_EXITED, TIMED_OUT, poll_sentinel_worker
from athena.execution.runtimes.worker_drain import drain_worker_output
from athena.execution.runtimes.worker_events import exit_event, output_event

__all__ = ["PowerShellRuntime"]


class PowerShellRuntime(BaseRuntime):
    """Minimal persistent PowerShell runtime using a marker protocol."""

    name = "powershell"
    aliases: tuple[str, ...] = ("pwsh", "ps1", "cmd")
    start_cmd: list[str] | None = None

    @staticmethod
    def available() -> bool:
        return shutil.which("pwsh") is not None or shutil.which("powershell") is not None

    def _make_session(
        self,
        *,
        env=None,
        cwd=None,
        sandbox_root=None,
        network_policy=None,
        writable_paths=None,
        read_only_paths=(),
        resource_limits=None,
    ) -> "_PSSession":
        cmd = "pwsh" if shutil.which("pwsh") else "powershell"
        sess = _PSSession(
            env=env,
            cwd=cwd,
            start_cmd=[cmd, "-NoProfile", "-NoLogo"],
            sandbox_root=sandbox_root,
            network_policy=network_policy,
            writable_paths=writable_paths,
            read_only_paths=read_only_paths,
            resource_limits=resource_limits,
        )
        sess.start()
        return sess

    def _run(self, session, request, execution_id):
        yield from session.run(request.source, request.timeout, execution_id)

    def _interrupt_session(self, session) -> None:
        session.interrupt()

    def _close_session(self, session) -> None:
        session.close()


class _PSSession:
    """One long-lived PowerShell process speaking the marker protocol."""

    def __init__(
        self,
        env=None,
        cwd=None,
        start_cmd=None,
        sandbox_root=None,
        network_policy=None,
        writable_paths=None,
        read_only_paths=(),
        resource_limits=None,
    ):
        self.env = env or {}
        self.cwd = cwd
        self.start_cmd = start_cmd
        self.sandbox_root = sandbox_root
        self.network_policy = network_policy
        self.writable_paths = writable_paths
        self.read_only_paths = read_only_paths
        self.resource_limits = resource_limits
        self.process: subprocess.Popen | None = None
        self.output_queue: queue.Queue = queue.Queue()
        self.done = threading.Event()
        self.exit_code: int | None = 0
        self._exit_lock = threading.Lock()
        self._marker: str | None = None

    def start(self) -> None:
        self.process = spawn_owned(
            list(self.start_cmd) if self.start_cmd else ["powershell", "-NoProfile", "-NoLogo"],
            env=self.env,
            cwd=self.cwd,
            sandbox_root=self.sandbox_root,
            network_policy=self.network_policy,
            writable_paths=self.writable_paths,
            read_only_paths=self.read_only_paths,
            resource_limits=self.resource_limits,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=0,
            encoding="utf-8",
            errors="replace",
        )
        threading.Thread(
            target=self._handle_stream, args=(self.process.stdout, False), daemon=True
        ).start()
        threading.Thread(
            target=self._handle_stream, args=(self.process.stderr, True), daemon=True
        ).start()

    def close(self) -> None:
        if self.process:
            kill_tree(self.process)
            try:
                if self.process.stdin is not None:
                    self.process.stdin.close()
                if self.process.stdout is not None:
                    self.process.stdout.close()
            except Exception:  # rationale: closing a dead process stream is best effort
                pass
            self.process = None

    def interrupt(self) -> None:
        if self.process and self.process.poll() is None:
            interrupt_group(self.process)

    def _handle_stream(self, stream, is_error):
        try:
            for line in iter(stream.readline, ""):
                marker_token = self._marker
                if marker_token and detect_end_of_execution(line, marker_token):
                    output, _, rest = line.partition(marker_token)
                    if output:
                        self.output_queue.put({"err": is_error, "text": strip_active_line(output)})
                    code = _parse_marker_exit_code(rest)
                    if code is not None:
                        with self._exit_lock:
                            self.exit_code = code
                    self.done.set()
                else:
                    stripped = strip_active_line(line)
                    if stripped:
                        self.output_queue.put({"err": is_error, "text": stripped})
        except ValueError:
            pass

    def run(self, code, timeout, execution_id):
        process = self.process
        if process is None or process.poll() is not None:
            self.close()
            self.start()
            process = self.process
        if process is None:
            yield ExecutionEvent(
                type=ExecutionEventType.EXITED,
                execution_id=execution_id,
                exit_status=ExecutionExitStatus.FAILED,
                exit_code=1,
            )
            return

        self.done.clear()
        self._marker = f"##athena_end_{secrets.token_hex(16)}##"
        with self._exit_lock:
            self.exit_code = 0
        try:
            # PowerShell marker protocol: wrap code in a script block and emit sentinel
            wrapped = (
                "{\n"
                f"{code}\n"
                "} ; $athena_rc = $LASTEXITCODE\n"
                f'Write-Output "{self._marker}$athena_rc"\n'
            )
            write_worker_payload(
                process,
                wrapped,
                framing="line",
            )
        except Exception:  # rationale: worker I/O loss is converted to an observable execution event
            yield ExecutionEvent(
                type=ExecutionEventType.STDERR,
                execution_id=execution_id,
                data=traceback.format_exc(),
            )
            self.close()
            self.start()
            yield ExecutionEvent(
                type=ExecutionEventType.EXITED,
                execution_id=execution_id,
                exit_status=ExecutionExitStatus.FAILED,
                exit_code=1,
            )
            return

        deadline = time.monotonic() + timeout.total_seconds() if timeout else None

        while True:
            outcome, detail = poll_sentinel_worker(
                get_item=self.output_queue.get,
                process=process,
                done_flag=self.done,
                deadline=deadline,
            )
            if outcome == TIMED_OUT:
                yield ExecutionEvent(
                    type=ExecutionEventType.EXITED,
                    execution_id=execution_id,
                    exit_status=ExecutionExitStatus.TIMED_OUT,
                    exit_code=None,
                )
                kill_tree(process)
                return
            if outcome == PROCESS_EXITED:
                with self._exit_lock:
                    self.exit_code = detail if detail is not None else 0
                break
            if outcome == DONE_FLAG:
                break
            if detail:
                yield output_event(execution_id, detail)

        for out in drain_worker_output(self.output_queue.get):
            yield output_event(execution_id, out)
        with self._exit_lock:
            exit_code = self.exit_code

        yield exit_event(execution_id, exit_code=exit_code)
