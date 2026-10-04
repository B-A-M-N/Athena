"""Typed capability facts recorded from each dispatch outcome.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the kernel decides *when* to observe; this module derives the
durable discovery gaps, capability needs, and strain that follow from what
actually happened.

The attribution rules are the point, and each is deliberately conservative:

* an ``unknown_capability`` preflight failure is a **gap**, established by
  canonical dispatch rather than by the model's own claim;
* a capability must fail **repeatedly** before it becomes a `repeated_failure`
  need -- one failure is noise, not a pattern;
* a success clears the failure count *and* increments successful turns, so
  recovered capabilities do not keep penalising selection.

Only the kernel records these facts; this module derives them.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import replace as dataclass_replace
from typing import Any

from athena.protocol.messages import CapabilityResultBlock

__all__ = ["FAILURES_BEFORE_REPEATED_NEED", "record_capability_observations"]

#: A capability must fail at least this many times before it is treated as a
#: pattern rather than noise.
FAILURES_BEFORE_REPEATED_NEED = 2

#: Bounded retention for derived gap/need lists on the run state.
_MAX_DERIVED = 32


async def record_capability_observations(
    kernel: Any,
    task: Any,
    state: Any,
    results: Any,
) -> None:
    """Persist typed capability facts for one turn's dispatch results."""
    gaps = {str(item.get("required_capability") or ""): dict(item) for item in state.discovery_gaps}
    needs = {str(item.get("need_id") or ""): dict(item) for item in state.capability_needs}
    for result in results:
        if not isinstance(result, CapabilityResultBlock):
            continue
        metadata = dict(result.metadata or {})
        for failure in metadata.get("preflight_failures") or ():
            if not isinstance(failure, Mapping) or failure.get("code") != "unknown_capability":
                continue
            capability_id = str(failure.get("capability_id") or result.capability_id or "")
            if not capability_id:
                continue
            gaps[capability_id] = {
                "gap_id": f"gap:{capability_id}",
                "required_capability": capability_id,
                "reason": "canonical dispatch established the capability is unavailable",
                "kind": "missing_affordance",
                "evidence": [
                    f"call:{result.call_id}",
                    "preflight:unknown_capability",
                ],
            }
        if result.ok:
            state.capability_failure_counts.pop(result.capability_id, None)
            old = state.substantive_strain
            state.substantive_strain = dataclass_replace(
                old, successful_turns=old.successful_turns + 1
            )
            await kernel._record_work_graph_observation(task, state, result)
            await kernel._record_work_graph_execution_progress(task, state, result)
            continue
        capability_id = result.capability_id
        failures = state.capability_failure_counts
        failures[capability_id] = failures.get(capability_id, 0) + 1
        if failures[capability_id] >= FAILURES_BEFORE_REPEATED_NEED:
            need_id = f"need:repeated_failure:{capability_id}"
            needs[need_id] = {
                "need_id": need_id,
                "kind": "repeated_failure",
                "description": "selected capability repeatedly failed",
                "required_capability": capability_id,
                "evidence": [
                    f"failure_count:{failures[capability_id]}",
                    f"call:{result.call_id}",
                ],
            }
            old = state.substantive_strain
            state.substantive_strain = dataclass_replace(
                old, repeated_failures=old.repeated_failures + 1
            )
        await kernel._record_work_graph_observation(task, state, result)
        await kernel._record_work_graph_execution_progress(task, state, result)
    state.discovery_gaps = list(gaps.values())[-_MAX_DERIVED:]
    state.capability_needs = list(needs.values())[-_MAX_DERIVED:]
    await kernel._task_store.update_metadata(
        task.id,
        {
            "_discovery_gaps": state.discovery_gaps,
            "_capability_needs": state.capability_needs,
        },
    )
