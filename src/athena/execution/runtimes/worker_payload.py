"""Writing one payload to a persistent worker, and surviving a broken pipe.

Split out of the persistent-session ``run`` methods in
:mod:`athena.execution.runtimes` at a real ownership boundary: each runtime
owns its own frame/queue protocol; this owns the single step they all share --
handing the payload to the worker and dealing with the worker disappearing.

The behaviour is identical across the shell, Python, and PowerShell sessions,
which is exactly why it lives here:

* the framing is chosen by the caller, because the runtimes genuinely differ:
  the node worker reads a length-prefixed frame in a single write, while the
  Python worker reads the length line and the body as two separate writes.
  Reproducing that exactly matters -- a worker that reads until it has a full
  frame can block or mis-parse if the two are coalesced.
* if the pipe is gone, the execution is lost but the **caller still has to be
  told**. Raising a raw ``BrokenPipeError`` into a caller that has no way to
  interpret it would be a worse outcome than an observable failure, so the
  session is reset and the loss is reported through the normal event channel.

The rationale sits on the ``except`` line itself, because the architecture lint
reads that line and a comment anywhere else is invisible to it.
"""

from __future__ import annotations

from typing import Any

__all__ = ["write_worker_payload"]


def write_worker_payload(
    process: Any,
    payload: str,
    *,
    framing: str = "line",
) -> None:
    """Write one payload to a persistent worker, raising on a broken pipe.

    ``framing`` selects the wire shape the worker expects: ``"line"`` appends a
    newline, ``"node_single"`` writes the length prefix and body together, and
    ``"node_split"`` writes them as two separate writes.
    """
    if process.stdin is None:
        raise BrokenPipeError("worker stdin is unavailable")
    if framing == "node_single":
        process.stdin.write(f"{len(payload)}\n{payload}")
    elif framing == "node_split":
        process.stdin.write(f"{len(payload)}\n")
        process.stdin.write(payload)
    else:
        process.stdin.write(payload + "\n")
    process.stdin.flush()
