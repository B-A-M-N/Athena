"""Bounded fallback sequencing for one inference attempt chain.

Split out of :mod:`athena.kernel.inference_retry` at a real ownership
boundary: the retry loop owns when an attempt runs; this module owns what the
*next* candidate is after a provider failure.

Two shapes exist and both were previously inlined at their call sites:

* a normal fallback excludes every route already attempted;
* a *same-model retry* is permitted only when nothing else is left, which
  happens after a context overflow where the retry narrows the request
  instead of changing the model.
"""

from __future__ import annotations

from typing import Any

from athena.context.compiler import CompiledContext
from athena.kernel.inference_fallback import prepare_fallback
from athena.models.router import ModelSelection
from athena.protocol.errors import ModelUnavailable, ProviderError
from athena.protocol.tasks import TaskSpec

__all__ = ["next_fallback"]


async def next_fallback(
    broker: Any,
    task: TaskSpec,
    compiled: CompiledContext,
    *,
    attempted: frozenset[tuple[str, str]],
    error: ProviderError,
) -> tuple[ModelSelection, CompiledContext, bool]:
    """Select the next candidate after ``error``.

    Returns ``(selection, compiled, same_model_retry)``.  Raises
    :class:`ModelUnavailable` when no candidate remains and a same-model
    retry is not warranted — re-running an already-exhausted route only
    spends budget to fail identically.
    """
    try:
        selection, narrowed = await prepare_fallback(
            broker, task, compiled, attempted=attempted, error=error
        )
        return selection, narrowed, False
    except ModelUnavailable:
        if len(attempted) != 1:
            raise
    # Nothing else is left; retry the same route with narrowed context.
    selection, narrowed = await prepare_fallback(
        broker, task, compiled, attempted=frozenset(), error=error
    )
    return selection, narrowed, True
