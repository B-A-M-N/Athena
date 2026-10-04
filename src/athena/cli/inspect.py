"""``athena inspect`` — deep task observability (BUILDSPEC §99).

Renders every facet of a task that survives in the system so a human can
reconstruct *why Athena did this*: status, parent/children, budget/usage,
which provider/model served each inference subturn, the result object, and a
chronological event timeline.

This is a pure read-only renderer. All data comes from the documented
``AthenaService`` accessors (get_task / get_result / inspect / stream_events)
plus the durable provider-usage store — the inspection never mutates anything.
"""

from __future__ import annotations

import sys
from typing import Any

from athena.cli import chat
from athena.protocol.events import Event
from athena.cli.inspect_render import (
    render_budget,
    render_capability_decisions,
    render_events,
    render_inference,
    render_provider_recoveries,
    render_result,
)

_SECTIONS = "—" * 60


class ProviderRecoveryUnavailable(RuntimeError):
    """The liability store could not be read; this is not an empty result."""


def _fmt(v: Any) -> str:
    if v is None:
        return "—"
    if hasattr(v, "value"):
        return str(v.value)
    return str(v)


def _num(n: Any) -> str:
    return "" if n is None else str(n)


async def _get_task(service: Any, task_id: Any):
    getter = getattr(service, "get_task", None)
    if getter is None:
        return None
    try:
        return await getter(task_id)
    except (NotImplementedError, AttributeError):
        return None


async def _get_events(service: Any, task_id: Any) -> list[Event]:
    stream = getattr(service, "stream_events", None)
    if stream is None:
        return []
    events: list[Event] = []
    try:
        async for ev in stream(task_id):
            if ev is not None:
                events.append(ev)
    except (NotImplementedError, AttributeError):
        return []
    except Exception:  # pragma: no cover
        return events
    return events


async def _get_provider_usage(service: Any, task_id: Any) -> list[dict]:
    """Read durable provider/model usage rows for ``task_id``, if available.

    Rows come from the service's ``ProviderUsageStore`` (one row per model
    attempt, including failed/fallback attempts). Purely defensive: services
    without a usage store simply yield no rows.
    """
    store = getattr(service, "_provider_usage_store", None)
    if store is None or not hasattr(store, "list_for_task"):
        return []
    try:
        return list(await store.list_for_task(task_id))
    except (NotImplementedError, AttributeError):
        return []
    except Exception:  # pragma: no cover - inspection must not crash on I/O
        return []


async def _get_provider_recoveries(service: Any, task_id: Any) -> list[dict]:
    """Read durable provider-outcome liabilities for task inspection."""
    getter = getattr(service, "list_provider_outcome_recoveries", None)
    if getter is None:
        return []
    try:
        return list(await getter(task_id=str(task_id)))
    except Exception as exc:  # pragma: no cover - inspection must remain read-only
        raise ProviderRecoveryUnavailable(
            f"provider outcome recovery is unavailable: {type(exc).__name__}: {exc}"
        ) from exc


















async def run_inspect(service: Any, task_id: str, *, verbose: bool = False) -> int:
    """Render a full inspection of ``task_id``. Returns process exit code."""
    task = await _get_task(service, task_id)
    events = await _get_events(service, task_id)

    status = None
    if task is None:
        # Try a structured inspect() or a get() fallback.
        inspect_fn = getattr(service, "inspect", None)
        if inspect_fn is not None:
            try:
                task = await inspect_fn(task_id)
            except Exception:  # pragma: no cover
                task = None
    if task is None:
        print(f"task {task_id}: not found", file=sys.stderr)
        return 1

    print(chat.bold("Task"))
    print(_SECTIONS)
    print(f"  id        : {task_id}")
    objective = (
        getattr(task, "objective", None)
        or (getattr(task, "result", None) and getattr(task.result, "summary", None))
        or ""
    )
    status = getattr(task, "status", None) or getattr(getattr(task, "result", None), "status", None)
    if isinstance(status, str):
        print(f"  status    : {status}")
    elif status is not None:
        print(f"  status    : {_fmt(status)}")
    if objective:
        print(f"  objective : {objective}")
    for attr, label in (
        ("created_at", "created_at"),
        ("deadline", "deadline"),
        ("parent_task_id", "parent"),
        ("session_id", "session"),
    ):
        val = getattr(task, attr, None)
        if val is not None and val != "":
            print(f"  {label:<10}: {_fmt(val)}")
    children = getattr(task, "child_task_ids", None) or getattr(task, "children", None) or []
    if children:
        print(f"  {'children':<10}: {', '.join(str(c) for c in children)}")

    result = getattr(task, "result", None)
    if result is None:
        getter = getattr(service, "get_result", None)
        if getter is not None:
            try:
                result = await getter(task_id)
            except Exception:  # pragma: no cover
                result = None

    await render_budget(task, result)
    render_result(result, task_id)

    usage_records = await _get_provider_usage(service, task_id)
    render_inference(events, usage_records)
    try:
        recoveries = await _get_provider_recoveries(service, task_id)
    except ProviderRecoveryUnavailable as exc:
        print(f"WARNING: {exc}", file=sys.stderr)
        print()
        print(chat.bold("Provider outcome recovery"))
        print(_SECTIONS)
        print("  <unavailable — liability state is not certified>")
        return 2
    render_provider_recoveries(recoveries)

    render_capability_decisions(events, verbose=verbose)

    render_events(events)

    return 0
