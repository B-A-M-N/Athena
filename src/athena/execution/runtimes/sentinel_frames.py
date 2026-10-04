"""Polling a worker that signals completion through a sentinel, not frames.

Split out of the PowerShell and shell session ``run`` methods in
:mod:`athena.execution.runtimes` at a real ownership boundary. Those workers do
not speak the node frame protocol -- they stream tagged output lines and set a
``done`` flag -- so they get their own poller rather than the frame poller in
:mod:`athena.execution.runtimes.worker_frames`.

The conditions differ from the frame protocol in two ways that matter, and both
are preserved here rather than unified away:

* the ``done`` flag is checked **before** the process, so a worker that
  finished cleanly is not misreported as having died in a race;
* when the process has exited, its real return code is captured under the exit
  lock rather than treated as a generic failure, because the caller reports
  that code as the execution's exit status.
"""

from __future__ import annotations

import queue
import time
from typing import Any

__all__ = ["CONTINUE", "DONE_FLAG", "PROCESS_EXITED", "TIMED_OUT", "poll_sentinel_worker"]

CONTINUE = "continue"
#: The worker set its completion flag.
DONE_FLAG = "done_flag"
#: The process exited without setting the flag; its return code is authoritative.
PROCESS_EXITED = "process_exited"
#: The deadline passed while the worker was still running.
TIMED_OUT = "timed_out"


def poll_sentinel_worker(
    *,
    get_item: Any,
    process: Any,
    done_flag: Any,
    deadline: float | None,
    poll_seconds: float = 0.1,
) -> tuple[str, Any]:
    """Poll a sentinel-signalling worker once and return ``(outcome, detail)``."""
    try:
        item = get_item(timeout=poll_seconds)
    except queue.Empty:
        if done_flag.is_set():
            return DONE_FLAG, None
        if process.poll() is not None:
            return PROCESS_EXITED, process.returncode
        if deadline and time.monotonic() > deadline:
            return TIMED_OUT, None
        return CONTINUE, None
    return CONTINUE, item
