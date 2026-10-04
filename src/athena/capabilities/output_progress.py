"""Bounded capability progress facts from executor output.

Split out of :mod:`athena.capabilities.dispatcher` at a real ownership
boundary: the dispatcher owns *whether* a capability runs and what it
resolved; this module owns the progress signal an executor emits while it is
still producing output.

The execution manager already publishes raw stdout/stderr events, and this
deliberately does not duplicate them. It exists so a capability-aware consumer
gets a stable lifecycle update -- how much has this call produced so far -- and
so executors never have to know the event log exists.

Progress is always marked ``determinate: False``. These are running
observations, not a completion signal; a consumer must not read the last
progress event as evidence that a call finished.
"""

from __future__ import annotations


from athena.protocol.capabilities import CapabilityRequest
from athena.protocol.events import EV

__all__ = ["CapabilityOutputAccumulator"]


class CapabilityOutputAccumulator:
    """Translate executor output into bounded capability progress facts.

    ExecutionManager already owns stdout/stderr events.  This companion
    signal gives capability-aware consumers a stable lifecycle update without
    duplicating the raw stream or making executors know about the event log.
    """

    def __init__(self, dispatcher, request: CapabilityRequest) -> None:
        self._dispatcher = dispatcher
        self._request = request
        self._bytes = 0

    async def chunk(self, text: str, *, stream: str = "stdout") -> None:
        self._bytes += len(str(text or "").encode("utf-8", errors="replace"))
        await self._dispatcher._emit(
            EV["CAPABILITY_PROGRESS"],
            {
                "call_id": self._request.call_id,
                "capability_id": self._request.capability_id,
                "message": f"{stream}: {self._bytes} bytes observed",
                "stream": stream,
                "bytes_observed": self._bytes,
                "determinate": False,
            },
            self._request.task_id,
            causal_id=self._request.call_id,
        )
