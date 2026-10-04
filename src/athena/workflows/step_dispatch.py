"""Durable prepare -> dispatch -> settle cycle for one workflow step item.

Split out of ``WorkflowExecutor._run_step`` at a real ownership boundary:
the executor decides which steps are ready and how items are scheduled; this
module owns what happens to one item's capability call.

The durable step-item transaction is the contract that matters here:

* an item is marked APPLYING *before* the provider call, so a crash leaves
  durable evidence that the effect may be in flight;
* **an unknown external outcome is never settled as an ordinary failure.**
  Marking it COMPLETE would let a later retry redispatch a side effect that
  was never reconciled, so the item stays incomplete and the run is marked
  recovery-required instead;
* a replayed receipt returns its recorded outcome without redispatching.

The declarative reference resolver moved here too: step arguments and
conditions are the same resolution surface, and keeping one implementation
prevents the two paths from disagreeing about what ``$item`` means.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.protocol.capabilities import (
    CapabilityRequest,
    CapabilityRequestOrigin,
    CapabilityResultStatus,
    DispatchDirectives,
)
from athena.protocol.continuations import SuspendedCall
from athena.protocol.ids import new_id
from athena.workflows.external_effects import external_transaction_id

__all__ = [
    "dispatch_step_item",
    "mutation_truth",
    "requires_external_recovery",
    "resolve_reference",
    "resolve_values",
    "workflow_directives",
]

#: External-effect states that mean the side effect provably landed.
_SETTLED_EXTERNAL = frozenset({"COMPLETED", "APPLIED", "COMPENSATED", "COMPENSATION_VERIFIED"})


def external_effect_is_settled(metadata: dict) -> bool:
    """Whether a result's external effect provably completed."""
    if bool(metadata.get("mutation")):
        return True
    external = metadata.get("external_effect")
    return isinstance(external, Mapping) and str(external.get("status") or "") in _SETTLED_EXTERNAL


async def dispatch_step_item(
    executor,
    *,
    outcome_type,
    step,
    item,
    item_index: int,
    inputs,
    outputs,
    task_id,
    session_id,
    workspace,
    profile,
    task_policy,
    task_budget,
    generated_call_depth: int,
    generated_call_chain: tuple[str, ...],
    execution_limiter,
    run_id,
    parent_call_id,
    parent_workflow_id,
    continuation_id,
):
    """Run one capability-backed step item to a settled or recovery outcome."""
    arguments = resolve_values(dict(step.arguments), inputs, outputs, item)
    transaction_id = (
        external_transaction_id(
            executor._dispatcher,
            executor._resolver,
            run_id,
            step.id,
            item_index,
            step.capability_id or "",
            arguments,
            workspace,
        )
        if run_id is not None
        else None
    )
    prepared = None
    if run_id is not None and executor._run_store is not None:
        prepared = await executor._run_store.prepare_step(
            run_id,
            step.id,
            item_index=item_index,
            capability_id=step.capability_id or "",
            arguments=arguments,
            transaction_id=transaction_id,
        )
        if prepared.get("replay"):
            return outcome_type(
                value=prepared.get("output"),
                failures=tuple(prepared.get("failures") or ()),
            )
        call_id = str(prepared["call_id"])
    else:
        call_id = new_id("workflow-call")
    if run_id is not None and executor._run_store is not None:
        await executor._run_store.step_transactions.mark_item_applying(
            run_id,
            step.id,
            item_index,
        )
    request = CapabilityRequest(
        capability_id=step.capability_id or "",
        arguments=arguments,
        task_id=task_id,
        session_id=session_id,
        call_id=call_id,
        origin=(
            CapabilityRequestOrigin.GENERATED
            if generated_call_depth
            else CapabilityRequestOrigin.TRUSTED_ORCHESTRATION
        ),
    )

    async def _dispatch():
        return await executor._dispatcher.dispatch(
            request,
            workspace=workspace,
            profile=profile,
            task_policy=task_policy,
            task_budget=task_budget,
            _generated_call_depth=generated_call_depth,
            _generated_call_chain=generated_call_chain,
            directives=workflow_directives(
                run_id=run_id,
                step=step,
                item_index=item_index,
                transaction_id=transaction_id,
                prepared=prepared,
                parent_call_id=parent_call_id,
                parent_workflow_id=parent_workflow_id,
            ),
        )

    if execution_limiter is None:
        result = await _dispatch()
    else:
        async with execution_limiter:
            result = await _dispatch()
    if isinstance(result, SuspendedCall):
        if run_id is not None and executor._run_store is not None:
            await executor._run_store.step_transactions.mark_item_suspended(
                run_id,
                step.id,
                item_index,
                approval_id=result.approval_id,
                continuation_id=await continuation_id(call_id),
            )
        return outcome_type(suspended=result)
    if result.status is not CapabilityResultStatus.OK:
        failure = f"{step.id}: {result.error or 'failed'}"
        mutation_known, mutation_unknown = mutation_truth(result, arguments)
        if mutation_unknown or requires_external_recovery(result, arguments):
            # Keep the durable item APPLYING.  Marking an
            # unknown external outcome COMPLETE would make a
            # later workflow retry redispatch—or silently
            # continue past—a side effect that was never
            # reconciled.
            return outcome_type(
                value=result.output,
                failures=(failure,),
                recovery_required=True,
                mutated=mutation_known,
            )
        if run_id is not None and executor._run_store is not None:
            await executor._run_store.step_transactions.mark_item_applied(
                run_id,
                step.id,
                item_index,
                output=result.output,
                failures=(failure,),
            )
            await executor._run_store.step_transactions.mark_item_complete(
                run_id,
                step.id,
                item_index,
                output=result.output,
                failures=(failure,),
            )
        return outcome_type(
            value=result.output,
            failures=(failure,),
            mutated=mutation_known,
        )
    if run_id is not None and executor._run_store is not None:
        await executor._run_store.step_transactions.mark_item_applied(
            run_id,
            step.id,
            item_index,
            output=result.output,
        )
        await executor._run_store.step_transactions.mark_item_complete(
            run_id,
            step.id,
            item_index,
            output=result.output,
        )
    metadata = dict(result.metadata or {})
    external = metadata.get("external_effect")
    mutated = bool(metadata.get("mutation")) or (
        isinstance(external, Mapping)
        and str(external.get("status") or "")
        in {
            "COMPLETED",
            "APPLIED",
            "COMPENSATED",
            "COMPENSATION_VERIFIED",
        }
    )
    return outcome_type(value=result.output, mutated=mutated)


def resolve_values(
    value: Any, inputs: Mapping[str, Any], outputs: Mapping[str, Any], current_item: Any = None
) -> Any:
    """Resolve small declarative references without allowing code execution."""
    if isinstance(value, Mapping):
        return {str(k): resolve_values(v, inputs, outputs, current_item) for k, v in value.items()}
    if isinstance(value, list):
        return [resolve_values(item, inputs, outputs, current_item) for item in value]
    if value == "$item":
        return current_item
    if isinstance(value, str) and value.startswith("$"):
        return resolve_reference(value, inputs, outputs, current_item)
    return value


def requires_external_recovery(result: Any, arguments: Mapping[str, Any]) -> bool:
    """Identify external results that cannot be reduced to an ordinary failure."""
    metadata = getattr(result, "metadata", None) or {}
    external = metadata.get("external_effect")
    if isinstance(external, Mapping):
        status = str(external.get("status") or "")
        if status in {
            "APPLYING",
            "APPLY_FAILED",
            "VERIFYING",
            "VERIFY_FAILED",
            "COMPENSATING",
            "COMPENSATION_SENT",
            "COMPENSATION_FAILED",
            "COMPENSATION_REJECTED",
            "COMPENSATION_VERIFY_FAILED",
            "RECOVERY_REQUIRED",
        }:
            response = external.get("response")
            if status != "APPLY_FAILED" or not isinstance(response, Mapping):
                return True
            try:
                return int(response.get("status") or 0) >= 500
            except (TypeError, ValueError):
                return True
    error = str(getattr(result, "error", None) or "").casefold()
    phase = str(arguments.get("phase") or "").casefold()
    return phase in {"apply", "verify", "compensate"} and (
        "recovery required" in error or "outcome is uncertain" in error
    )


def mutation_truth(
    result: Any,
    arguments: Mapping[str, Any],
) -> tuple[bool, bool]:
    """Classify mutation evidence before deciding whether failure is retryable."""
    metadata = getattr(result, "metadata", None) or {}
    if bool(metadata.get("mutation_unknown")):
        return False, True
    if "mutation" in metadata:
        return bool(metadata.get("mutation")), False
    external = metadata.get("external_effect")
    if isinstance(external, Mapping):
        status = str(external.get("status") or "")
        if status in {
            "COMPLETED",
            "APPLIED",
            "VERIFIED",
            "COMPENSATED",
            "COMPENSATION_VERIFIED",
        }:
            return True, False
        if status in {"APPLY_REJECTED", "APPLY_FAILED"}:
            response = external.get("response")
            if status == "APPLY_REJECTED":
                return False, False
            if isinstance(response, Mapping):
                try:
                    return False, int(response.get("status") or 0) >= 500
                except (TypeError, ValueError):
                    pass
            return False, True
        if status:
            return False, status in {
                "APPLYING",
                "VERIFYING",
                "COMPENSATING",
                "RECOVERY_REQUIRED",
                "COMPENSATION_SENT",
                "COMPENSATION_FAILED",
                "COMPENSATION_REJECTED",
                "COMPENSATION_VERIFY_FAILED",
            }
    phase = str(arguments.get("phase") or "").casefold()
    return False, phase in {"apply", "compensate"} and bool(arguments.get("transaction_id"))


def resolve_reference(
    value: str,
    inputs: Mapping[str, Any],
    outputs: Mapping[str, Any],
    current_item: Any,
) -> Any:
    if value == "$item":
        return current_item
    path = value[1:].split(".") if value.startswith("$") else ()
    if not path:
        return value
    if path[0] in {"input", "inputs"}:
        source, offset = inputs, 1
    elif path[0] in {"output", "outputs"}:
        source, offset = outputs, 1
    elif path[0] in inputs:
        # Short references such as $files remain convenient in task-local
        # workflow definitions while still resolving against data only.
        source, offset = inputs, 0
    else:
        return value
    current: Any = source.get(path[offset]) if len(path) > offset else None
    for part in path[offset + 1 :]:
        if isinstance(current, Mapping):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            current = current[index] if index < len(current) else None
        else:
            return value
    return current


def workflow_directives(
    *, run_id, step, item_index, transaction_id, prepared, parent_call_id, parent_workflow_id
):
    return DispatchDirectives(
        transaction_id=transaction_id,
        workflow_run_id=run_id,
        workflow_step_id=step.id,
        workflow_item_index=item_index,
        workflow_execution_id=str(prepared["execution_id"]) if prepared else None,
        workflow_parent_call_id=parent_call_id,
        workflow_parent_capability_id="workflow" if parent_call_id else None,
        workflow_id=parent_workflow_id,
    )
