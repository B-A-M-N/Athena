"""Run finalizer — terminal/paused result assembly (P1-10).

Extracted from AgentKernel. Mechanism, not a second authority: reality
compensation, the lifecycle's canonical finalize, usage summaries, and
message persistence all resolve through the bound :class:`AgentKernel`
instance (``self._k``). The kernel alone decides WHEN a run ends; this
module assembles HOW the terminal or paused boundary is written.
"""

from __future__ import annotations

from dataclasses import replace

import logging
from typing import TYPE_CHECKING

from athena.evidence import result_qualifies_as_work_evidence
from athena.kernel.termination import TerminationDecision
from athena.kernel.work_graph_completion import WorkGraphReconciliation
from athena.protocol.messages import CapabilityResultBlock
from athena.protocol.models import ModelResponse
from athena.protocol.tasks import TaskResult, TaskSpec, TaskStatus, UsageSummary


from athena.kernel.final_transcript import assistant_message_for, results_message






if TYPE_CHECKING:
    from athena.kernel.kernel import AgentKernel

__all__ = ["RunFinalizer"]

_logger = logging.getLogger("athena.kernel")


class RunFinalizer:
    """Terminal/paused boundary mechanism owned by AgentKernel."""

    def __init__(self, kernel: AgentKernel) -> None:
        self._k = kernel

    async def _finalize(self, task, state, status: TaskStatus, reason: str) -> TaskResult:
        return await self._finalize_decision(
            task,
            state,
            TerminationDecision(
                terminal=True,
                status=status,
                reason=reason,
            ),
        )

    async def _finalize_decision(self, task, state, decision: TerminationDecision) -> TaskResult:
        completion = None
        if self._k._reality_coordinator is not None:
            completion = await self._k._reality_coordinator.prepare_completion(task, decision)
            decision = completion.decision
        reconciliation = await self._k._reconcile_work_graph(
            task,
            state,
            decision,
            existing=completion.reconciliation if completion is not None else None,
        )
        if (
            decision.status is TaskStatus.COMPLETE
            and reconciliation is not None
            and not reconciliation.is_complete
        ):
            decision = replace(
                decision,
                status=reconciliation.status,
                reason=reconciliation.reason or decision.reason,
                unresolved=self._merge_unresolved(
                    decision.unresolved,
                    reconciliation.unresolved_milestones,
                ),
            )
        if self._k._reality_coordinator is not None:
            cleanup_status = await self._k._reality_coordinator.discard_incomplete(task.id, decision.status)
            if cleanup_status is TaskStatus.RECOVERY_REQUIRED:
                decision = replace(
                    decision,
                    status=TaskStatus.RECOVERY_REQUIRED,
                    reason=f"{decision.reason}; reality compensation requires recovery",
                )

        await self._emit_model_escalation_outcome(
            task,
            state,
            decision.status or TaskStatus.FAILED,
        )
        result = await self._k._lifecycle.finalize(
            task,
            decision=decision,
            usage=UsageSummary(
                input_tokens=state.input_tokens,
                output_tokens=state.output_tokens,
                model_calls=state.model_calls,
                cost_usd=state.cost,
                cost_known=state.cost_known,
                duration_ms=state.elapsed_ms,
            ),
        )
        if completion is not None and completion.committed:
            try:
                await self._k._reality_coordinator.mark_finalized(task.id)
            except Exception as exc:  # noqa: BLE001 - task result is already durable
                # The completion journal is deliberately replayable.  Do not
                # turn an already persisted terminal task into an exception
                # merely because the final journal tombstone was interrupted;
                # startup reconciliation will close it on the next run.
                _logger.warning(
                    "could not finalize reality completion journal for %s: %s",
                    task.id,
                    exc,
                )
        return result

    async def _reconcile_work_graph(
        self,
        task,
        state,
        decision: TerminationDecision,
        *,
        existing: WorkGraphReconciliation | None = None,
    ) -> WorkGraphReconciliation | None:
        """Return the graph's typed terminal reconciliation, if one applies."""
        status = decision.status or TaskStatus.FAILED
        if status is not TaskStatus.COMPLETE:
            return None
        if existing is not None:
            return existing
        from athena.kernel.work_graph_completion import reconcile_work_graph_on_complete

        return await reconcile_work_graph_on_complete(task, state, status)

    @staticmethod
    def _merge_unresolved(*groups: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(
            item
            for group in groups
            if group
            for item in group
            if item
        ))

    async def _emit_model_escalation_outcome(self, task, state, status) -> None:
        if state.model_escalation is None or state.model_escalation_outcome_emitted:
            return
        successful_work = bool(state.work_evidence)
        if status is TaskStatus.COMPLETE and successful_work:
            outcome = "completed_with_observable_work"
        elif status in {TaskStatus.FAILED, TaskStatus.PARTIAL, TaskStatus.RECOVERY_REQUIRED}:
            outcome = "did_not_produce_accepted_work"
        else:
            outcome = "no_outcome_yet"
        await self._k._emit(
            "ModelEscalationOutcome",
            {**state.model_escalation, "outcome": outcome, "status": status.value},
            task,
        )
        state.model_escalation_outcome_emitted = True

    # ------------------------------------------------------------------ #
    # Persistence / event / misc helpers
    # ------------------------------------------------------------------ #

    async def _paused_result(self, task, state, status: TaskStatus, reason: str) -> TaskResult:
        """End the run leaving the task in a paused (non-terminal) status.

        The task keeps its WAITING_* status — NOT terminal — so `wait_for`
        keeps polling and the durable continuation can relaunch it. Usage
        consumed so far is checkpointed without writing a terminal result.
        """
        try:
            if self._k._budgets is not None:
                persist_budget = getattr(self._k._budgets, "_persist_usage", None)
                if persist_budget is not None:
                    await persist_budget(task.id)
        except Exception:  # noqa: BLE001 — paused return must not fail the run
            _logger.warning("budget checkpoint on pause failed for %s", task.id)
        await self._k._emit(
            "TaskSlotReleased",
            {"status": status.value, "reason": reason},
            task,
        )
        return TaskResult(
            task_id=task.id,
            status=status,
            summary=reason,
            usage=UsageSummary(
                input_tokens=state.input_tokens,
                output_tokens=state.output_tokens,
                model_calls=state.model_calls,
                cost_usd=state.cost,
                cost_known=state.cost_known,
                duration_ms=state.elapsed_ms,
            ),
        )

    async def _append_final_response(self, task: TaskSpec, response: ModelResponse) -> None:
        """Persist a terminal text-only assistant answer to the session store.

        The non-terminal path appends assistant responses so resumed sessions
        see the animated transcript. A final answer (no capability calls) was
        previously never stored, so a resumed session missed it. Persist it here,
        guarding only the current-process duplicate-append fast path. Durable
        message receipts remain the correctness boundary across restarts.
        """
        if response.request_id in self._k._response_append_cache:
            return
        message = assistant_message_for(task, response)
        if not any((getattr(b, "text", "") or "") for b in message.blocks):
            return
        appended = await self._k._append_assistant_message(message)
        if not appended:
            if response.request_id:
                self._k._response_append_cache.add(response.request_id)
            return
        await self._k._emit(
            "TaskMessage",
            {
                "message_id": message.id,
                "role": message.role.value,
                "text": message.conversation_text(),
            },
            task,
        )
        self._k._response_append_cache.add(response.request_id)

    async def _append_results(self, task: TaskSpec, blocks, *, calls=()) -> None:
        if not blocks:
            return
        state = self._k._runs.get(task.id)
        if state is not None:
            calls_by_id = {getattr(call, "call_id", ""): call for call in calls}
            for block in blocks:
                if not isinstance(block, CapabilityResultBlock):
                    continue
                evidence = result_qualifies_as_work_evidence(
                    block,
                    call=calls_by_id.get(block.call_id),
                )
                if evidence is not None and evidence.call_id not in {
                    item.call_id for item in state.work_evidence
                }:
                    state.work_evidence.append(evidence)
        message = results_message(task, blocks)
        await self._k._messages.append(message)
        await self._k._emit(
            "TaskMessage",
            {
                "message_id": message.id,
                "role": message.role.value,
                "text": message.conversation_text(),
            },
            task,
        )
