"""Shared outcome classification for persistent runtime workers.

Split out of the ``run`` methods in :mod:`athena.execution.runtimes` at a real
ownership boundary. Each runtime keeps its own protocol -- the node worker
speaks length-prefixed frames, the Python worker parses completion markers, and
the shell and PowerShell workers key off a sentinel -- but every one of them
polls for the same four conditions and they must agree on what each means.

That agreement is the point of sharing it. In particular:

* an **empty poll is not a failure.** The worker may simply still be running,
  so an empty result only becomes a death (the process is gone) or a timeout
  (the deadline passed) once that is actually true;
* a **reported failure is not a clean finish.** A worker signalling
  ``ok: false`` produced a broken execution, and reporting it as an exit with
  code 0 would tell the caller the opposite of what happened;
* the **deadline is checked on every poll**, not only on an empty one. A worker
  streaming continuous output never hits the empty branch, so a deadline
  checked only there would never fire.
"""

from __future__ import annotations

import queue
import time
from typing import Any

__all__ = [
    "CONTINUE",
    "DIED",
    "DONE",
    "FAILED",
    "TIMED_OUT",
    "classify_node_frame",
    "poll_worker",
]

CONTINUE = "continue"
DONE = "done"
FAILED = "failed"
TIMED_OUT = "timed_out"
DIED = "died"


def poll_worker(
    *,
    get_item: Any,
    process: Any,
    deadline: float | None,
    classify: Any,
    poll_seconds: float = 0.1,
) -> tuple[str, Any]:
    """Poll the worker once and return ``(outcome, detail)``.

    ``classify`` maps a received item to ``(outcome, detail)``. The caller
    supplies it because only the runtime knows how its own frames are shaped;
    everything about *when to give up* lives here.
    """
    try:
        item = get_item(timeout=poll_seconds)
    except queue.Empty:
        if process.poll() is not None:
            return DIED, None
        if deadline is not None and time.monotonic() > deadline:
            return TIMED_OUT, None
        return CONTINUE, None
    return classify(item)


def classify_node_frame(item):
    """Classify one node-worker frame."""
    ftype = item.get("type")
    if ftype == "done":
        return (DONE, item) if item.get("ok", True) else (FAILED, item)
    if ftype == "out" and item.get("data"):
        return CONTINUE, {"stream": "stdout", "data": item["data"]}
    if ftype == "err":
        return CONTINUE, {"stream": "stderr", "data": item.get("data", "")}
    return CONTINUE, None
