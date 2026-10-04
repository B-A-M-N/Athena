"""Framed protocol line classification for the persistent generated runtime.

Split out of :class:`~athena.synthesis.runtime.PersistentGeneratedSession`
at a real ownership boundary: the session owns the child process and its
lifetime; this module owns what each framed line *means*.

The generated child speaks a line protocol with three sentinels -- ``__HOST__``
for a mediated host call, ``__RESULT__`` for completion, ``__ERROR__`` for
failure -- and anything else is ordinary program output that is accumulated
and returned to the caller verbatim.

Classifying here rather than inline keeps the protocol in one place. The
sentinel names are the entire contract between the parent and the generated
child, and a helper that says "this line is a host call" is far easier to
audit against the child-side writer than an inline prefix test buried in a
read loop.
"""

from __future__ import annotations

import json

__all__ = [
    "HOST_FRAME",
    "RESULT_FRAME",
    "ERROR",
    "ERROR_FRAME",
    "FrameKind",
    "HOST",
    "RESULT",
    "classify_frame",
    "decode_error_frame",
]

#: The child is asking the parent to make a mediated host call.
HOST_FRAME = b"__HOST__"
#: The child finished successfully.
RESULT_FRAME = b"__RESULT__"
#: The child failed; the remainder carries the error.
ERROR_FRAME = b"__ERROR__"

#: What a single protocol line represents.
FrameKind = str

HOST = "host"
RESULT = "result"
ERROR = "error"
OUTPUT = "output"


def classify_frame(line: bytes) -> FrameKind:
    """Return what one framed protocol line represents."""
    if line.startswith(HOST_FRAME):
        return HOST
    if line.startswith(RESULT_FRAME):
        return RESULT
    if line.startswith(ERROR_FRAME):
        return ERROR
    return OUTPUT


def decode_error_frame(line: bytes) -> str:
    """Extract the error text from an ``__ERROR__`` frame.

    The child may send either a bare string or a JSON object with an ``error``
    key. A malformed payload falls back to the raw text rather than raising,
    because the failure being reported is the one that already happened.
    """
    error = line[len(ERROR_FRAME) :].decode("utf-8", errors="replace").strip()
    try:
        error = str(json.loads(error).get("error") or error)
    except (TypeError, ValueError):
        pass
    return error
