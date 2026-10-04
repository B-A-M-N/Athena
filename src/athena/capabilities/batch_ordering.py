"""Deciding whether one dispatch may run in parallel with its siblings.

Split out of :class:`~athena.capabilities.dispatch_mechanisms.DispatchOrdering`
at a real ownership boundary, and the boundary is a correctness one: this
decision is what stands between two concurrent batches and a lost update.

The rule is that a call may parallelize only when its independence is
*provable*. Anything else serializes on a dispatcher-owned lane. What is not
provable is the interesting case: a write, delete, child-spawn, or external
call that names **no concrete resource** cannot show that it does not collide
with a sibling mutating ambient state, so it is treated as ambient and
serialized even though nothing concrete is contended.

Three carve-outs let the common cases run concurrently, and each is
deliberate:

* **Nested-dispatch mediators** bypass the lane. They already run inside a
  governed child operation and re-entering the lane is not reentrant.
* **Isolated reality routes** bypass the workspace-wide ambient lane. The
  route already selected an isolated execution domain; keeping it on the
  ambient lane would erase that isolation's benefit and reintroduce head-of-line
  blocking between unrelated operations.
* **Named-path calls** bypass the lane because they are already serialized on
  their own per-resource lock.

Workflow ``run``/``trial`` use a *separate* envelope lane rather than the
ambient one. Their implementation awaits child dispatches, and holding the
child-operation lane across that await is not reentrant -- folding them into the
ambient lane would deadlock rather than merely serialize.
"""

from __future__ import annotations

import asyncio
from typing import Any

from athena.concurrency import ReferenceCountedKeyedLocks
from athena.protocol.capabilities import (
    CapabilityRequest,
    DispatchDirectives,
    EffectClass,
)
from athena.protocol.reality import ExecutionDisposition
from athena.protocol.tasks import WorkspaceSpec
from athena.capabilities.dispatch_helpers import is_ordering_sensitive

__all__ = ["batch_order_lanes"]


def batch_order_lanes(
    *,
    request: CapabilityRequest,
    workspace: WorkspaceSpec,
    effects: tuple[EffectClass, ...],
    reality_gate_obj: Any,
    has_resource_keys: Any,
    order_lanes: ReferenceCountedKeyedLocks,
    workflow_lanes: ReferenceCountedKeyedLocks,
    directives: DispatchDirectives | None = None,
    descriptor: Any | None = None,
    executor: Any | None = None,
) -> list[tuple[asyncio.Lock, ReferenceCountedKeyedLocks]]:
    """Ordering for one call, or [] when it may parallelize.

    Resource-ambiguous dependency-bearing calls — a write/delete/child/
    external with no concrete named resource — cannot prove independence
    from siblings mutating ambient state, so they serialize on a
    dispatcher-owned lane keyed by the workspace/reality boundary and the
    governed resource class (item 5). Two concurrent batches therefore
    share one lane instead of each building an unrelated per-batch lock.
    Named-path calls (already per-resource-locked) and pure reads bypass
    the lane.  Workflow run/trial calls use a separate envelope lane:
    their implementation awaits child dispatches, and holding the child
    operation lane across that await is not reentrant.
    """
    if getattr(executor, "mediates_nested_dispatch", False):
        return []
    if not is_ordering_sensitive(effects):
        return []
    # A trusted reality route has already selected an isolated execution
    # domain.  Keeping it on the workspace-wide ambient lane would erase
    # that isolation's concurrency benefit and recreate head-of-line
    # blocking between unrelated operations.
    if directives is not None and directives.reality_tier == "isolated":
        return []
    reality_gate = reality_gate_obj
    if (
        reality_gate is not None
        and descriptor is not None
        and not (
            request.task_id
            and (
                reality_gate.active_branch(request.task_id) is not None
                or reality_gate.checkpoint_id(request.task_id) is not None
            )
        )
    ):
        classification = reality_gate.classify(
            request,
            directives.reality_tier if directives is not None else None,
            effects,
            descriptor,
            workspace=workspace,
        )
        if classification.disposition is ExecutionDisposition.ISOLATED:
            return []
    if has_resource_keys(request, workspace, effects):
        return []
    boundary = workspace.id or workspace.root
    arguments = request.arguments or {}
    if request.capability_id == "workflow" and arguments.get("operation") in {
        "run",
        "trial",
    }:
        envelope_identity = (
            arguments.get("run_id") or request.call_id or arguments.get("workflow_id")
        )
        if envelope_identity:
            envelope_key = (boundary, "workflow-envelope", str(envelope_identity))
            return [
                (
                    workflow_lanes.acquire_reference(envelope_key),
                    workflow_lanes,
                )
            ]
    lane_key = (boundary, "ambient-order-lane")
    return [
        (
            order_lanes.acquire_reference(lane_key),
            order_lanes,
        )
    ]
