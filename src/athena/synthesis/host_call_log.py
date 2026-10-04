"""Recording the outcome of a mediated generated-tool host call.

Split out of :class:`~athena.synthesis.runtime.GeneratedToolHost` at a real
ownership boundary: the host owns *admitting and dispatching* a call; this
module owns what the host records about the call afterwards.

The ``calls`` log is the audit trail for everything generated code asked the
host to do, and it is written for **every** outcome, including the refusals --
that is the point. A rejected or failed call that left no record would make
the host look quieter than it is, and the log is what an operator reads to
reconstruct what a generated tool actually attempted.

A non-``OK`` result, a suspension, and an exception are all recorded before
the corresponding ``GeneratedHostError`` is raised, so a caller that catches
the error still leaves evidence behind.

Plain-text capability output is not an error: a native capability may
legitimately return text, so a JSON decode failure falls back to the raw
string rather than failing the call.
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ["decode_host_output", "record_host_call"]


def record_host_call(
    host: Any,
    *,
    capability_id: str,
    arguments: dict[str, Any],
    status: str,
    error: str | None = None,
    metadata: dict[str, Any] | None = None,
) -> None:
    """Append one entry to the host's call audit trail."""
    entry: dict[str, Any] = {
        "capability_id": capability_id,
        "arguments": dict(arguments),
        "status": status,
    }
    if error is not None:
        entry["error"] = error
    if metadata is not None:
        entry["metadata"] = dict(metadata)
    host.calls.append(entry)


def decode_host_output(output: Any) -> Any:
    """Return the JSON value of a capability output, or the raw text."""
    if not output:
        return None
    try:
        return json.loads(output)
    except json.JSONDecodeError:
        # Native capabilities may intentionally return plain text. Keep
        # that value JSON-compatible for the child protocol.
        return output
