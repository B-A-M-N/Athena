"""Retaining a successful deterministic call sequence as a workflow candidate.

Split out of :class:`~athena.knowledge.pipeline.KnowledgePipeline` at a real
ownership boundary: the pipeline observes a run; this module decides what a
run may teach.

This is deliberately conservative, and the exclusions are the point:

* **only successful, ordinary capability calls with JSON arguments are
  retained.** Creation, delegation, workflow control, and scratch/synthesis
  calls are excluded because replaying those automatically would create an
  unbounded or task-owned loop.
* **a sequence must be long enough to be a procedure and short enough to be
  reviewable** -- below two calls there is no procedure, above the bound the
  sequence is not something an operator can meaningfully audit.
* the candidate is **durable but not promoted**. Nothing here injects it into
  another task without explicit review.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping

from typing import Any

from athena.protocol.messages import utcnow

__all__ = ["NON_PROCEDURAL_CAPABILITIES", "propose_workflow", "trace_signature"]

_logger = logging.getLogger("athena.knowledge")

#: Capabilities excluded from procedure retention.  Replaying these
#: automatically would create an unbounded or task-owned loop.
NON_PROCEDURAL_CAPABILITIES = frozenset({"delegate", "workflow", "scratch", "synthesis", "capsule"})

#: Bounds on a retained sequence: too short is not a procedure, too long is
#: not reviewable.
MIN_PROCEDURAL_CALLS = 2
MAX_PROCEDURAL_CALLS = 32


async def propose_workflow(
    task: Any,
    result: Any,
    *,
    transcript: list[Any] | None,
    workflows: Any,
    events: Any,
    transcript_reader: Any,
    pending_traces: dict,
) -> None:
    if workflows is None or not getattr(task, "id", None):
        return
    try:
        from athena.protocol.affordances import AffordanceScope
        from athena.protocol.messages import CapabilityCallBlock, CapabilityResultBlock
        from athena.workflows.models import Workflow, WorkflowStep

        transcript = transcript if transcript is not None else await transcript_reader(task)
        calls: list[CapabilityCallBlock] = []
        results: dict[str, CapabilityResultBlock] = {}
        for message in transcript:
            for block in getattr(message, "blocks", ()):
                if isinstance(block, CapabilityCallBlock):
                    calls.append(block)
                elif isinstance(block, CapabilityResultBlock):
                    results[block.call_id] = block
        eligible = [
            call
            for call in calls
            if results.get(call.call_id) is not None
            and results[call.call_id].ok
            and call.capability_id not in NON_PROCEDURAL_CAPABILITIES
        ]
        if len(eligible) < MIN_PROCEDURAL_CALLS or len(eligible) > MAX_PROCEDURAL_CALLS:
            return
        steps = tuple(
            WorkflowStep(
                id=f"step_{index}",
                capability_id=call.capability_id,
                arguments=dict(call.arguments or {}),
            )
            for index, call in enumerate(eligible, 1)
        )
        signature = trace_signature(steps)
        workspace = getattr(task, "workspace", None)
        status = getattr(result.status, "value", result.status)
        verification = {
            "status": str(status or "unknown"),
            "evidence_count": len(getattr(result, "evidence", ()) or ()),
            "artifact_count": len(getattr(result, "artifacts", ()) or ()),
            "mutation_count": len(getattr(result, "mutations", ()) or ()),
        }
        observation_kwargs = {
            "workspace_id": getattr(workspace, "id", None),
            "workspace_revision": getattr(workspace, "revision", None),
            "verification": verification,
            "observed_at": utcnow().isoformat(),
        }
        find_candidate = getattr(workflows, "find_candidate_by_signature", None)
        if find_candidate is not None:
            existing = await find_candidate(signature)
            if existing is not None:
                record_observation = getattr(workflows, "record_candidate_observation", None)
                updated = (
                    await record_observation(
                        existing.id,
                        task_id=task.id,
                        steps=steps,
                        **observation_kwargs,
                    )
                    if record_observation is not None
                    else existing
                )
                if events is not None:
                    await events.append_event(
                        "WorkflowCandidateObserved",
                        {
                            "workflow_id": existing.id,
                            "task_id": task.id,
                            "successful_observations": (
                                (updated or existing).provenance.get("successful_observations", 1)
                            ),
                        },
                        task_id=task.id,
                        session_id=getattr(task, "session_id", None),
                    )
                return
        persist_pending = getattr(workflows, "save_pending_observation", None)
        if callable(persist_pending):
            observed = await persist_pending(
                signature,
                task_id=task.id,
                steps=steps,
                **observation_kwargs,
            )
            lifecycle = str(getattr(observed, "lifecycle_state", ""))
            if lifecycle == "CANDIDATE":
                if events is not None:
                    await events.append_event(
                        "WorkflowCandidateRecorded",
                        {
                            "workflow_id": getattr(observed, "id", None),
                            "task_id": task.id,
                            "steps": len(steps),
                            "trace_signature": signature,
                            "successful_observations": getattr(observed, "provenance", {}).get(
                                "successful_observations", 2
                            ),
                            "source": "repeated_successful_task_traces",
                        },
                        task_id=task.id,
                        session_id=getattr(task, "session_id", None),
                    )
            return

        pending = pending_traces.get(signature)
        if pending is None or pending[0] == task.id:
            pending_traces[signature] = (task.id, steps)
            return

        # Two independent successful traces are the minimum repeatability
        # proof for task-derived workflow induction. Generalize only now,
        # after the second observation, and keep both observations in the
        # candidate's provenance for review.
        from athena.workflows.mining import merge_observation

        first_task_id, first_steps = pending
        seed = Workflow.create(
            name=f"task-{first_task_id[:12]} procedure",
            description="Candidate workflow induced from repeated successful capability calls",
            steps=first_steps,
            scope=AffordanceScope.CANDIDATE,
            task_scope=first_task_id,
            provenance={
                "origin": "successful_task_trace",
                "task_id": first_task_id,
                "call_count": len(first_steps),
                "trace_signature": signature,
                "observed_task_ids": [first_task_id],
                "successful_observations": 1,
                "observations": [
                    {
                        "task_id": first_task_id,
                        "steps": [step.to_record() for step in first_steps],
                    }
                ],
            },
        )
        workflow = merge_observation(seed, task_id=task.id, steps=steps)
        pending_traces.pop(signature, None)
        await workflows.save(workflow)
        if events is not None:
            await events.append_event(
                "WorkflowCandidateRecorded",
                {
                    "workflow_id": workflow.id,
                    "steps": len(workflow.steps),
                    "successful_observations": workflow.provenance.get(
                        "successful_observations", 2
                    ),
                    "source": "repeated_successful_task_traces",
                },
                task_id=task.id,
                session_id=getattr(task, "session_id", None),
            )
        return
    except Exception as exc:
        _logger.warning("workflow candidate proposal failed: %s", exc)


def trace_signature(steps: tuple[Any, ...]) -> str:
    """Stable shape signature retaining operation and argument schemas."""
    import hashlib
    import json

    shape = [
        {
            "capability": getattr(step, "capability_id", None),
            "workflow": getattr(step, "workflow_id", None),
            "arguments": _argument_shape(getattr(step, "arguments", {}) or {}),
        }
        for step in steps
    ]
    return hashlib.sha256(
        json.dumps(shape, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def _argument_shape(value: Any, *, key: str = "") -> Any:
    if isinstance(value, Mapping):
        return {
            str(name): (
                str(item).casefold()
                if str(name).casefold() in {"operation", "action", "method", "type"}
                else _argument_shape(item, key=str(name))
            )
            for name, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, list):
        return [_argument_shape(item, key=key) for item in value]
    if isinstance(value, tuple):
        return [_argument_shape(item, key=key) for item in value]
    if value is None or isinstance(value, (bool, int, float)):
        return type(value).__name__
    return "string"
