"""Normalizing requested capabilities into a capability policy at intake.

Split out of :mod:`athena.service.task_intake` at a real ownership boundary:
intake owns building the ``TaskSpec``; this module owns reconciling the two
ways a caller can express the same request.

A caller may pass ``requested_capabilities`` or a full ``capability_policy``.
Supplying both is allowed only when they agree -- if the requested set and the
policy's ``allow`` set differ, the caller's two statements about what the task
may do contradict each other, and guessing which one to honour would silently
widen or narrow authority. The conflict is refused instead.

When only ``requested_capabilities`` is given it becomes the ``allow`` set,
which is the narrowest policy that permits exactly what was asked for. Nothing
else is inferred: no effects, no ask rules, no deny rules.
"""

from __future__ import annotations

from typing import Any

from athena.protocol.capability_policy import CapabilityPolicy

__all__ = ["normalize_requested_capabilities"]


def normalize_requested_capabilities(
    requested_capabilities: Any,
    capability_policy: CapabilityPolicy | None,
) -> CapabilityPolicy | None:
    """Return the policy for a task, refusing contradictory requests."""
    if not requested_capabilities:
        return capability_policy
    requested = tuple(sorted(requested_capabilities))
    if capability_policy is not None and set(requested) != set(capability_policy.allow):
        raise ValueError("requested_capabilities conflicts with capability_policy.allow")
    return capability_policy or CapabilityPolicy(allow=requested)
