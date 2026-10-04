"""Admission gates for capability calls made by generated code.

Split out of :class:`~athena.synthesis.runtime.GeneratedToolHost` at a real
ownership boundary, and this one is a trust boundary.

Generated Python runs in a restricted child that was handed a mediated host
API. Every one of these gates exists because that child is **untrusted
protocol input**, not a trusted collaborator:

* the capability must have been **declared** for this tool. A live executor
  receives the immutable capability set observed during validation; without
  that declaration the child could reach any capability in the system by
  guessing an id. ``None`` is the validation/inference mode, where nothing was
  declared and the dispatcher still applies full policy;
* **depth, cycle, and budget** limits bound what generated code can do
  indirectly. Depth stops runaway nesting, the cycle check stops
  A-calls-B-calls-A, and the call budget stops a long-running loop from
  spending unbounded task resources;
* argument shape is validated before dispatch, so a malformed child request
  fails at the boundary rather than somewhere deeper.

Every rejection raises :class:`GeneratedHostError` with an explicit message.
Generated code gets no way to observe an internal reason -- it simply cannot
make the call.
"""

from __future__ import annotations

from typing import Any

__all__ = ["check_host_call_admission"]


def check_host_call_admission(
    *,
    capability_id: Any,
    arguments: Any,
    allowed_capabilities: frozenset[str] | None,
    call_depth: int,
    max_depth: int,
    call_chain: tuple[str, ...],
    calls_made: int,
    max_calls: int,
    error: type[Exception],
) -> None:
    """Raise ``error`` unless this generated host call is admissible."""
    if not isinstance(capability_id, str) or not capability_id.strip():
        raise error("host capability_id must be a non-empty string")
    if not isinstance(arguments, dict):
        raise error("host capability arguments must be an object")
    if allowed_capabilities is not None and capability_id not in allowed_capabilities:
        raise error(f"host capability {capability_id!r} was not declared for this tool")
    if call_depth >= max_depth:
        raise error(f"generated host call depth exceeded ({max_depth})")
    if capability_id in call_chain:
        raise error(f"generated host call cycle detected for {capability_id!r}")
    if calls_made >= max_calls:
        raise error(f"generated host call budget exceeded ({max_calls})")
