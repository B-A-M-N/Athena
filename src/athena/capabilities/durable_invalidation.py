"""Durable claim invalidation after a recorded mutation.

Split out of :mod:`athena.capabilities.dispatcher` at a real ownership
boundary: the dispatcher owns recording a mutation and stamping the receipt;
this module owns telling the rest of the system that whatever a resource
previously *proved* about the world is now stale.

That distinction is the whole point. A mutation is durable the moment it is
recorded, but any VERIFIED claim, cached projection, or derived index about
the mutated resource is now describing a world that no longer exists. Without
this callback a capability that mutated a file would leave its own earlier
verification standing as if nothing had changed.

The callback is service-composed rather than constructed here, and it is
optional: with no callback attached there is nothing to notify, which is a
supported configuration rather than an error. Failures are logged and
swallowed -- invalidation is bookkeeping about a mutation that already
happened, so failing it must not retroactively fail the mutation.
"""

from __future__ import annotations

import logging
from typing import Any

__all__ = ["notify_durable_invalidation"]

_logger = logging.getLogger("athena.capabilities.dispatcher")


async def notify_durable_invalidation(
    callback: Any,
    *,
    task_id: str,
    result: Any,
) -> None:
    """Tell the durable-invalidation owner that a resource was mutated."""
    if callback is None:
        return
    mutation = (result.metadata or {}).get("mutation") or {}
    resource = str(mutation.get("resource") or "")
    if not resource:
        return
    try:
        outcome = callback(
            task_id,
            resource,
            mutation_id=mutation.get("mutation_id"),
            mutation_event_sequence=(result.metadata or {}).get("mutation_event_sequence"),
            mutation_sequence=(result.metadata or {}).get("mutation_sequence"),
        )
        if outcome is not None and hasattr(outcome, "__await__"):
            await outcome
    except Exception as exc:
        _logger.warning("durable claim invalidation failed: %s", exc)
