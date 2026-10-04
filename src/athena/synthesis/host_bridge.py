"""The parent-side bridge for a generated child's host-call frame.

Split out of :class:`~athena.synthesis.runtime.PersistentGeneratedSession`
at a real ownership boundary, and it is a trust boundary.

The generated child asks the parent to run a capability; the child never gets
a handle to anything. This function performs that one mediated action and
returns a plain JSON response.

Two properties matter:

* **every** outcome is a response, never an exception. An unparseable frame, a
  missing host, a refused call, and a genuine bug all return
  ``{"ok": False, ...}`` so the child always receives something it can decode.
  Letting an exception escape would break the framing loop on the parent.
* the two failure shapes are distinguished. A ``GeneratedHostError`` is a
  governed refusal and reports its own code, failure class, and recovery
  action, so the child can react to *why* it was denied. Anything else is an
  infrastructure failure with a generic recovery action -- an unexpected bug
  must not masquerade as a policy decision.
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ["host_frame_response"]


async def host_frame_response(
    line: bytes,
    host: Any,
    *,
    host_error: type[Exception],
    host_frame: bytes,
) -> dict[str, Any]:
    """Run one mediated host call framed by the child and return its response."""
    try:
        request = json.loads(line[len(host_frame) :])
        if host is None:
            raise host_error("generated host is unavailable in this context")
        value = await host.call(request["capability_id"], request["arguments"])
        return {"ok": True, "value": value}
    except Exception as exc:  # rationale: the child always receives a failed call, never an exception
        if isinstance(exc, host_error):
            return {"ok": False, "error": str(exc), "failure": exc.to_record()}
        return {
            "ok": False,
            "error": str(exc),
            "failure": {
                "code": "host_bridge_exception",
                "failure_class": "infrastructure_failure",
                "recovery_action": "inspect_environment_and_retry",
                "message": str(exc),
            },
        }
