"""Bounded stderr accumulation for a generated child process.

Split out of :class:`~athena.synthesis.runtime.PersistentGeneratedSession` at a
real ownership boundary: the session owns the child process and its lifetime;
this module owns draining and reading its stderr.

Two behaviours are deliberate:

* the drain runs as its own task so a child that writes a lot to stderr cannot
  fill its pipe buffer and deadlock -- the parent is always reading;
* reading is **relative to a mark**. Each invocation takes the current stderr
  length before it runs and reads from that offset afterwards, so an error
  reported for one call contains only that call's stderr rather than
  everything the process has ever written.
"""

from __future__ import annotations

import asyncio

__all__ = ["mark_stderr", "read_stderr_since", "stderr_text_since"]


async def read_stderr_since(stream: asyncio.StreamReader, buffer: list[bytes]) -> None:
    """Drain ``stream`` into ``buffer`` until it closes or is cancelled."""
    try:
        while True:
            chunk = await stream.read(4096)
            if not chunk:
                return
            buffer.append(chunk)
    except asyncio.CancelledError:
        return


def mark_stderr(buffer: list[bytes]) -> int:
    """Return the offset marking the start of a new invocation's stderr."""
    return len(buffer)


def stderr_text_since(buffer: list[bytes], start: int) -> str:
    """Return the stderr written since ``start``, decoded leniently."""
    return b"".join(buffer[start:]).decode("utf-8", errors="replace")
