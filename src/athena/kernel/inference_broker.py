"""Inference broker — routing, provider attempts, cost accounting (P1-10).

Extracted from AgentKernel. Mechanism, not a second authority: every model
selection, provider call, fallback attempt, usage row, and budget reservation
resolves through an explicit :class:`InferencePorts` bundle, so the broker
observes exactly the capabilities the kernel composed for it. The kernel
remains the only component that decides WHEN inference happens; this module
holds HOW one inference attempt is selected, attempted, metered, and
reconciled.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Mapping

from athena.context.compiler import CompiledContext
from athena.kernel.inference_budget import bound_request_to_budget
from athena.kernel.inference_reconciler import reconcile_receipt
from athena.kernel.inference_policy import (
    escalation_note,
    escalation_reason,
    escalated_quality_floor,
    is_quality_floor_escalated,
)
from athena.kernel.inference_ports import InferencePorts, trusted_cache_namespace
from athena.kernel.inference_retry import invoke_with_retries
from athena.kernel.inference_stream import consume_provider_stream
from athena.kernel.inference_identity import _request_fingerprint  # noqa: F401
from athena.kernel.inference_prefix import observe_prefix
from athena.kernel.route_metadata import inference_metadata, replay_metadata
from athena.models.tokens import ModelTokenEstimator
from athena.models.router import ModelSelection
from athena.protocol.models import ModelRequirements
from athena.protocol.models import (
    ModelDelta,
    ModelRequest,
    ModelResponse,
)
from athena.protocol.tasks import (
    TaskSpec,
)
from athena.protocol.context import SubstantiveStrain


from athena.kernel.utility_inference import UtilityInferenceRunner

if TYPE_CHECKING:
    from athena.kernel.kernel import RunState

__all__ = ["InferenceBroker"]

FALLBACK_ATTEMPTS = 8

_logger = logging.getLogger("athena.kernel")


@dataclass(frozen=True)
class _AttemptBudget:
    remaining: dict[str, Any] | None
    worst_cost: Decimal | None
    input_estimate: int | None


class InferenceBroker:
    """Per-attempt inference mechanism owned by AgentKernel."""

    def __init__(self, ports: InferencePorts) -> None:
        self._ports = ports
        self._fallback_attempts = FALLBACK_ATTEMPTS

    # ------------------------------------------------------------------ #
    # Port projections (explicit, narrow)
    # ------------------------------------------------------------------ #
    @property
    def ports(self) -> InferencePorts:
        """The explicit capability bundle this broker may observe."""
        return self._ports

    def _trusted_cache_namespace(self, task: Any = None) -> str:
        return trusted_cache_namespace(self._ports, task)

    def _inference_metadata(self, selection: ModelSelection) -> dict[str, Any]:
        """The route/cache envelope for one selection."""
        return inference_metadata(self._ports, selection)

    async def _fault_point(self, name: str) -> None:
        hook = self._ports.fault_hook
        if hook is None:
            return
        result = hook(name)
        import asyncio

        if asyncio.iscoroutine(result):
            await result

    async def _reconcile_receipt(
        self,
        task: TaskSpec,
        receipt: Mapping[str, Any],
        *,
        response: ModelResponse,
        request: ModelRequest,
        estimator: ModelTokenEstimator,
        selection: ModelSelection,
    ) -> None:
        """Finish durable budget/provider accounting before replay returns."""
        await reconcile_receipt(
            self,
            task,
            receipt,
            response=response,
            request=request,
            estimator=estimator,
            selection=selection,
        )

    async def _account_successful_attempt(
        self,
        task: TaskSpec,
        *,
        request: ModelRequest,
        response: ModelResponse,
        receipt: Mapping[str, Any],
        selection: ModelSelection,
        estimator: ModelTokenEstimator,
        reservation: bool,
        worst_cost: Decimal | None,
        attempt_usage_id: str | None,
        attempt_started: float,
        role: str,
    ) -> Decimal | None:
        from athena.kernel.inference_accounting import account_successful_attempt

        return await account_successful_attempt(
            self,
            task,
            request=request,
            response=response,
            receipt=receipt,
            selection=selection,
            estimator=estimator,
            reservation=reservation,
            worst_cost=worst_cost,
            attempt_usage_id=attempt_usage_id,
            attempt_started=attempt_started,
            role=role,
        )

    async def _select_model(
        self,
        task: TaskSpec,
        compiled: CompiledContext,
        *,
        state: RunState | None = None,
        exclude: frozenset[str | tuple[str, str]] = frozenset(),
        relax_context: bool = False,
    ) -> ModelSelection:
        caps = set(compiled.requirements.required_capabilities)

        requirements = ModelRequirements(
            required_capabilities=frozenset(caps),
            estimated_input_tokens=getattr(compiled.requirements, "estimated_input_tokens", 0),
            minimum_context_window_tokens=(
                None
                if relax_context
                else getattr(compiled.requirements, "minimum_context_window_tokens", None)
            ),
            requested_output_tokens=getattr(compiled.requirements, "requested_output_tokens", None),
        )
        # Quality floor (P1-16): the task policy's declared floor is the
        # base; a run that keeps needing tool-input corrections escalates
        # one tier for its remaining turns — a cheap model that cannot
        # produce well-formed calls costs more in retries than a stronger
        # model costs in tokens.
        policy = task.model_policy
        escalated_policy = escalated_quality_floor(policy, state)
        was_escalated = is_quality_floor_escalated(policy, escalated_policy)
        if was_escalated:
            policy = escalated_policy
            strain = getattr(state, "substantive_strain", None) or SubstantiveStrain()
            await self._emit(
                "ModelEscalationSelected",
                {
                    "reason": escalation_reason(state),
                    "from_floor": task.model_policy.min_quality_tier,
                    "to_floor": policy.min_quality_tier,
                    "strain": strain.to_record(),
                },
                task,
            )
        selection = await self._ports.router.select(
            policy=policy,
            requirements=requirements,
            exclude=exclude,
        )
        if was_escalated and state is not None:
            state.model_escalation = escalation_note(
                policy=task.model_policy,
                escalated=policy,
                state=state,
                selection=selection,
            )
        return selection

    async def _budget_preflight(
        self,
        task: TaskSpec,
        request: ModelRequest,
        *,
        selection: ModelSelection,
        estimator: ModelTokenEstimator,
        effective_policy,
    ) -> tuple[ModelRequest, Decimal | None, Mapping[str, Any] | None]:
        """Bound tokens and reserve-ready worst cost before durable receipts."""
        return await bound_request_to_budget(
            self._ports.budgets,
            task,
            request,
            selection=selection,
            estimator=estimator,
        )

    async def _prepare_attempt_receipt(
        self,
        task: TaskSpec,
        request: ModelRequest,
        *,
        request_fingerprint: str,
        selection: ModelSelection,
        worst_cost: Decimal | None,
    ) -> dict[str, Any]:
        """Create or restore the durable receipt for one provider attempt."""
        response_store = self._ports.responses
        if response_store is None:
            return {}
        receipt = await response_store.prepare(
            task_id=task.id,
            request_fingerprint=request_fingerprint,
            request_id=request.request_id,
            provider=selection.provider,
            model=selection.model,
            reservation_amount=worst_cost,
            idempotency_semantics=str(request.metadata.get("idempotency_semantics") or "none"),
        )
        budgets = self._ports.budgets
        if budgets is not None:
            for stale in await response_store.list_unreleased_reservations(task.id):
                stale_amount = Decimal(str(stale.get("reservation_amount") or "0"))
                if stale_amount > 0:
                    await budgets.release_model_cost(
                        task.id,
                        stale_amount,
                        reservation_id=str(stale["attempt_id"]),
                    )
                await response_store.mark_attempt_reservation_released(str(stale["attempt_id"]))
        return receipt

    @staticmethod
    def _apply_receipt_identity(request: ModelRequest, receipt: Mapping[str, Any]) -> ModelRequest:
        """Adopt durable request/idempotency identity prepared by the store."""
        stored_request_id = str(receipt.get("request_id") or "")
        if stored_request_id and stored_request_id != request.request_id:
            request = replace(request, request_id=stored_request_id)
        idempotency_key = str(receipt.get("idempotency_key") or receipt.get("attempt_id") or "")
        if idempotency_key and request.metadata.get("idempotency_key") != idempotency_key:
            request = replace(
                request,
                metadata={**dict(request.metadata), "idempotency_key": idempotency_key},
            )
        return request

    async def _reserve_attempt_budget(
        self,
        task: TaskSpec,
        *,
        request: ModelRequest,
        receipt: Mapping[str, Any],
        worst_cost: Decimal | None,
    ) -> bool:
        """Re-assert the idempotent reservation and persist its receipt marker."""
        response_store = self._ports.responses
        budgets = self._ports.budgets
        if budgets is None or worst_cost is None:
            return False
        reservation_id = str(receipt.get("attempt_id") or request.request_id)
        await budgets.reserve_model_cost(
            task.id,
            worst_cost,
            reservation_id=reservation_id,
        )
        if response_store is not None and not receipt.get("reservation_applied_at"):
            await response_store.mark_reservation_applied(attempt_id=str(receipt["attempt_id"]))
        return True

    async def _invoke(
        self,
        task: TaskSpec,
        state: RunState,
        selection: ModelSelection,
        compiled: CompiledContext,
        *,
        inference_kind: str | None = None,
    ) -> ModelResponse:
        return await invoke_with_retries(
            self,
            task,
            state,
            selection,
            compiled,
            inference_kind=inference_kind,
        )

    async def _attempt_metadata(
        self, task: TaskSpec, compiled: CompiledContext, selection: ModelSelection
    ) -> dict[str, Any]:
        """Collect cache/replay metadata once for one provider attempt."""
        cache_metadata = await self._observe_prefix(task, compiled, selection)
        if cache_metadata.get("boundary") is not None:
            await self._emit("CacheBoundary", cache_metadata["boundary"], task)
        replay_metadata_value = replay_metadata(self._ports, compiled, selection)
        if replay_metadata_value.get("boundary") is not None:
            await self._emit(
                "InferenceReplayBoundary",
                {
                    "boundary": replay_metadata_value["boundary"],
                    "provider": selection.provider,
                    "model": selection.model,
                },
                task,
            )
        return {**cache_metadata, **replay_metadata_value}

    async def _observe_prefix(
        self, task: TaskSpec, compiled: CompiledContext, selection: ModelSelection
    ) -> dict[str, Any]:
        """Observe one rendered prefix exactly once per provider attempt.

        When the kernel wired its own seam, defer to it so the observation
        stays countable through the single kernel-owned entry point.
        """
        observer = self._ports.prefix_observer
        if observer is not None:
            return await observer(task, compiled, selection)
        return await self.observe_prefix(task, compiled, selection)

    async def observe_prefix(
        self, task: TaskSpec, compiled: CompiledContext, selection: ModelSelection
    ) -> dict[str, Any]:
        """The prefix-observation mechanism itself (no seam indirection)."""
        return await observe_prefix(self, task, compiled, selection)

    def _replay_metadata(
        self,
        compiled: CompiledContext,
        selection: ModelSelection,
    ) -> dict[str, Any]:
        return replay_metadata(self._ports, compiled, selection)

    async def _consume(
        self,
        task: TaskSpec,
        state: RunState,
        provider,
        request: ModelRequest,
        *,
        estimator: ModelTokenEstimator | None = None,
        request_fingerprint: str | None = None,
        attempt_id: str | None = None,
    ) -> ModelResponse:
        return await consume_provider_stream(
            self,
            task,
            state,
            provider,
            request,
            estimator=estimator,
            request_fingerprint=request_fingerprint,
            attempt_id=attempt_id,
        )

    async def utility_inference(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        role: str = "summarizer",
        task_id: str | None = None,
        session_id: str | None = None,
        metadata: Mapping[str, Any] | None = None,
        budget_task_id: str | None = None,
    ) -> str | None:
        """Delegate best-effort auxiliary mechanics to the focused runner."""
        return await UtilityInferenceRunner(self).run(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            role=role,
            task_id=task_id,
            session_id=session_id,
            metadata=metadata,
            budget_task_id=budget_task_id,
        )

    async def _relay_delta(self, task: TaskSpec, delta: ModelDelta) -> None:
        if delta.reasoning:
            await self._emit("ModelReasoningDelta", {"text": delta.reasoning}, task)
        if self._ports.token_sink is not None and delta.text:
            await self._maybe_await(self._ports.token_sink(delta.text))
        if delta.text:
            await self._emit("ModelDelta", {"text": delta.text}, task)

    async def _emit(self, type_: str, payload: dict, task: TaskSpec) -> None:
        events = self._ports.events
        if events is None:
            return
        await events.append_event(
            type_,
            dict(payload),
            task_id=task.id,
            session_id=task.session_id,
        )

    @staticmethod
    async def _maybe_await(value) -> None:
        import inspect

        if inspect.isawaitable(value):
            await value
