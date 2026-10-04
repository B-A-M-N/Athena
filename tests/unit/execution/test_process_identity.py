"""PID plus process-start identity prevents control races."""

import os

from athena.execution.manager import ExecutionManager
from athena.execution.process_tree import process_start_identity


class _Process:
    pid = os.getpid()

    @staticmethod
    def poll():
        return None


class _Session:
    process = _Process()


class _Runtime:
    def __init__(self) -> None:
        self._sessions = {"session-1": _Session()}

    def owns_process(self, session_id: str, pid: int, start_identity: str | None = None) -> bool:
        session = self._sessions.get(session_id)
        if session is None:
            return False
        return session.process.pid == pid and (
            start_identity is None or process_start_identity(pid) == start_identity
        )


def test_owned_process_requires_matching_start_identity():
    manager = ExecutionManager()
    manager._cancellation_registry.task_sessions["task-1"] = [(_Runtime(), "session-1")]
    identity = process_start_identity(os.getpid())

    assert identity is not None
    assert manager.owns_process("task-1", os.getpid(), identity)
    assert not manager.owns_process("task-1", os.getpid(), "not-this-process")
