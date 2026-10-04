"""Draining the tail of a sentinel worker's output queue.

Split out of the PowerShell and shell session ``run`` methods in
:mod:`athena.execution.runtimes` at a real ownership boundary: the poll loop
decides *when the worker is finished*; this owns the few lines of output that
may still be sitting in the queue at that moment.

The bounded retry count matters. The worker has signalled completion, but its
final lines may still be in flight, so the queue is drained with a few short
waits rather than a single read that could return empty and lose real output.
It is bounded rather than exhaustive because the worker is done -- anything
still missing after the retries is genuinely not coming.
"""

from __future__ import annotations

import queue
from typing import Any

__all__ = ["drain_worker_output"]


def drain_worker_output(get_item: Any, *, attempts: int = 3, wait: float = 0.2) -> list[Any]:
    """Return up to ``attempts`` remaining output items, stopping at the first gap."""
    out: list[Any] = []
    for _ in range(attempts):
        try:
            out.append(get_item(timeout=wait))
        except queue.Empty:
            break
    return out
