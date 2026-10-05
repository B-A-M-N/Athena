"""AgentKernel — the single authoritative reasoning loop (INV-001).

This is the *only* loop in Athena. Schedulers, ACP, MCP, interfaces, and all
capabilities route through :meth:`AgentKernel.run_task` (BEHAVIORSPEC BHV-001,
BHV-002). The loop is a faithful, non-obscuring realisation of the canonical
pseudocode (BUILDSPEC §§17-18):

    acquire -> while True:
        assert_runnable
        emit iteration-started
        compile context             (BUILD_CONTEXT)
        select model                (SELECT_MODEL)
        invoke model, streaming     (MODEL_REQUEST -> MODEL_RESPONSE)
        capability calls?
            yes -> dispatch (single path; INV-004) -> record results -> loop
            no  -> evaluate termination
                   -> terminal? -> finalize
                   -> else -> loop
"""

from __future__ import annotations

import asyncio
import hashlib
import inspect
import json
import logging
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import TYPE_CHECKING, Any, Mapping, cast

from athena.concurrency import ReferenceCountedKeyedLocks
from athena.context.compiler import CompiledContext, ContextCompiler
from athena.models.registry import ProviderRegistry
from athena.models.tokens import ModelTokenEstimator

# Token/cost helpers are owned by `kernel.tokens`. These aliases keep the
# historical `athena.kernel.kernel` import path working for integrations and
# tests; the implementation lives in exactly one place.
from athena.kernel.tokens import (  # noqa: F401 (compatibility re-export)
    actual_model_cost as _actual_model_cost,
    input_tokens_of as _input_tokens_of,
    worst_case_cost as _worst_case_cost,
)
from athena.models.router import (
    ModelSelection,
)
from athena.protocol.capabilities import DispatchProvenance
from athena.protocol.context import SubstantiveStrain
from athena.protocol.errors import (
    ProviderError,
    RequestCancelled,
)
from athena.protocol.ids import new_id
from athena.protocol.messages import (
    CapabilityCallBlock,
    CapabilityResultBlock,
    Message,
    Provenance,
    SourceType,
    TextBlock,
    TrustClass,
    utcnow,
)
from athena.protocol.models import (
    ModelDelta,
    ModelRequest,
    ModelResponse,
)
from athena.protocol.policy import DEFAULT_PRINCIPAL_ID
from athena.protocol.tasks import (
    ResourceBudget,
    TaskResult,
    TaskSpec,
    TaskStatus,
)
from athena.state.events import EventStore
from athena.state.messages import MessageStore
from athena.state.tasks import TaskStore

from athena.tasks.budgets import BudgetStateUnavailable
from athena.tasks.work_graph import TaskWorkGraph
from athena.kernel.inference_broker import InferenceBroker
from athena.kernel.capability_observations import record_capability_observations
from athena.kernel.clarification_intercept import intercept_clarification
from athena.kernel.interpreter_subturn import run_interpreter_subturn
from athena.kernel.interpreter_dispatch import (
    bind_dispatch_kwargs,
    interpreter_call_block,
)
from athena.kernel.work_graph_completion import verify_work_graph_on_complete
from athena.kernel.work_graph_template import (
    COMPLEX_CODING,
    WORK_CLASS_KEY,
    build_default_work_graph,
    evidence_resolver_for,
)
from athena.kernel.work_graph_observation import record_work_graph_observation
from athena.kernel.work_graph_activation import (
    activate_next_work_graph_node,
    activate_work_graph_node,
    record_work_graph_execution_progress,
)
from athena.kernel.inference_ports import InferencePorts
from athena.kernel.messages import assistant_message as _assistant_message
from athena.kernel.run_finalizer import RunFinalizer
from athena.kernel.continuations_coordinator import (
    ContinuationCoordinator,
)
from athena.kernel.recovery_dispatch import RecoveryDispatchMechanism
from athena.kernel.steering_support import SteeringSupport
from athena.kernel.run_state import (
    DiscoveryRunState,
    InferenceRunState,
    RecoveryRunState,
    RunAccountingState,
    WorkProgressState,
)
from athena.kernel.context_support import ContextSupport
from athena.kernel.pack_hook_support import PackHookSupport
from athena.kernel.retry_recovery import GeneratedRetryMechanism
from athena.kernel.dispatch import DispatchResult
from athena.kernel.dispatch_corrections import ToolInputCorrectionMechanism
from athena.kernel.observation_dispatch import ObservationDispatchMechanism
from athena.kernel.lifecycle import TaskLifecycle
from athena.evidence import WorkEvidence, result_qualifies_as_work_evidence
from athena.kernel.termination import TerminationDecision, TerminationEvaluator
from athena.protocol.workflows import WorkflowRunner
from athena.interpreter.context import InterpreterContext  # noqa: F401 (annotation)
from athena.interpreter.protocol import InterpreterProposal  # noqa: F401 (annotation)
from athena.interpreter.triggering import (  # noqa: F401 (re-exported for tests)
    observation_warrants_subturn,
)

if TYPE_CHECKING:
    from athena.models.router import ModelRouter

__all__ = ["AgentKernel"]

_logger = logging.getLogger("athena.kernel")

def _bookkeeping_failure(what: str, task: TaskSpec | str | None, exc: BaseException) -> None:
    """Log a critical-bookkeeping failure visibly (P1-11).

    Cost/audit/telemetry persistence must never fail the task, but silent
    ``except: pass`` means Athena completes work while its evidence
    disappears without a trace. This logs at warning with task identity so
    operators can detect evidence loss; call sites that also own an event
    sink emit a diagnostic as well.
    """
    task_id = task if isinstance(task, str) else getattr(task, "id", None)
    _logger.warning(
        "bookkeeping failure: %s (task=%s): %s: %s",
        what,
        task_id or "?",
        type(exc).__name__,
        exc,
    )


@dataclass
class RunState:
    """Per-``run_task`` state decomposed by data responsibility (audit item 21)."""

    task: TaskSpec
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    accounting: RunAccountingState = field(default_factory=RunAccountingState)
    inference: InferenceRunState = field(default_factory=InferenceRunState)
    recovery: RecoveryRunState = field(default_factory=RecoveryRunState)
    discovery: DiscoveryRunState = field(default_factory=DiscoveryRunState)
    work: WorkProgressState = field(default_factory=WorkProgressState)

    def __post_init__(self) -> None:
        raw_limit = (self.task.metadata or {}).get("speculation_recovery_attempts", 1)
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            limit = 1
        self.recovery.speculative_recovery_limit = max(0, min(limit, 2))
        raw_generated_limit = (self.task.metadata or {}).get("generated_recovery_attempts", 1)
        try:
            generated_limit = int(raw_generated_limit)
        except (TypeError, ValueError):
            generated_limit = 1
        self.recovery.generated_recovery_limit = max(0, min(generated_limit, 2))

    @property
    def start(self) -> datetime:
        return self.accounting.start

    @property
    def iterations(self) -> int:
        return self.accounting.iterations

    @iterations.setter
    def iterations(self, value: int) -> None:
        self.accounting.iterations = value

    @property
    def model_calls(self) -> int:
        return self.accounting.model_calls

    @model_calls.setter
    def model_calls(self, value: int) -> None:
        self.accounting.model_calls = value

    @property
    def input_tokens(self) -> int:
        return self.accounting.input_tokens

    @input_tokens.setter
    def input_tokens(self, value: int) -> None:
        self.accounting.input_tokens = value

    @property
    def output_tokens(self) -> int:
        return self.accounting.output_tokens

    @output_tokens.setter
    def output_tokens(self, value: int) -> None:
        self.accounting.output_tokens = value

    @property
    def cost(self) -> Decimal:
        return self.accounting.cost

    @cost.setter
    def cost(self, value: Decimal) -> None:
        self.accounting.cost = value

    @property
    def cost_known(self) -> bool:
        return self.accounting.cost_known

    @cost_known.setter
    def cost_known(self, value: bool) -> None:
        self.accounting.cost_known = value

    @property
    def request_id(self) -> str | None:
        return self.inference.request_id

    @request_id.setter
    def request_id(self, value: str | None) -> None:
        self.inference.request_id = value

    @property
    def provider(self) -> str | None:
        return self.inference.provider

    @provider.setter
    def provider(self, value: str | None) -> None:
        self.inference.provider = value

    @property
    def inference_attempt_id(self) -> str | None:
        return self.inference.inference_attempt_id

    @inference_attempt_id.setter
    def inference_attempt_id(self, value: str | None) -> None:
        self.inference.inference_attempt_id = value

    @property
    def budget_wall_time_remaining_s(self) -> float | None:
        return self.accounting.budget_wall_time_remaining_s

    @budget_wall_time_remaining_s.setter
    def budget_wall_time_remaining_s(self, value: float | None) -> None:
        self.accounting.budget_wall_time_remaining_s = value

    @property
    def budget_wall_time_checkpoint_s(self) -> float:
        return self.accounting.budget_wall_time_checkpoint_s

    @budget_wall_time_checkpoint_s.setter
    def budget_wall_time_checkpoint_s(self, value: float) -> None:
        self.accounting.budget_wall_time_checkpoint_s = value

    @property
    def tool_correction_counts(self) -> dict[str, int]:
        return self.inference.tool_correction_counts

    @property
    def substantive_strain(self) -> SubstantiveStrain:
        return self.inference.substantive_strain

    @substantive_strain.setter
    def substantive_strain(self, value: SubstantiveStrain) -> None:
        self.inference.substantive_strain = value

    @property
    def model_escalation(self) -> dict[str, Any] | None:
        return self.inference.model_escalation

    @model_escalation.setter
    def model_escalation(self, value: dict[str, Any] | None) -> None:
        self.inference.model_escalation = value

    @property
    def model_escalation_outcome_emitted(self) -> bool:
        return self.inference.model_escalation_outcome_emitted

    @model_escalation_outcome_emitted.setter
    def model_escalation_outcome_emitted(self, value: bool) -> None:
        self.inference.model_escalation_outcome_emitted = value

    @property
    def speculative_failure_records(self) -> list[dict[str, Any]]:
        return self.recovery.speculative_failure_records

    @speculative_failure_records.setter
    def speculative_failure_records(self, value: list[dict[str, Any]]) -> None:
        self.recovery.speculative_failure_records = value

    @property
    def speculative_recovery_attempts(self) -> int:
        return self.recovery.speculative_recovery_attempts

    @speculative_recovery_attempts.setter
    def speculative_recovery_attempts(self, value: int) -> None:
        self.recovery.speculative_recovery_attempts = value

    @property
    def speculative_recovery_rejections(self) -> int:
        return self.recovery.speculative_recovery_rejections

    @speculative_recovery_rejections.setter
    def speculative_recovery_rejections(self, value: int) -> None:
        self.recovery.speculative_recovery_rejections = value

    @property
    def speculative_recovery_pending(self) -> bool:
        return self.recovery.speculative_recovery_pending

    @speculative_recovery_pending.setter
    def speculative_recovery_pending(self, value: bool) -> None:
        self.recovery.speculative_recovery_pending = value

    @property
    def speculative_recovery_limit(self) -> int:
        return self.recovery.speculative_recovery_limit

    @property
    def generated_recovery_records(self) -> list[dict[str, Any]]:
        return self.recovery.generated_recovery_records

    @generated_recovery_records.setter
    def generated_recovery_records(self, value: list[dict[str, Any]]) -> None:
        self.recovery.generated_recovery_records = value

    @property
    def generated_recovery_attempts(self) -> int:
        return self.recovery.generated_recovery_attempts

    @generated_recovery_attempts.setter
    def generated_recovery_attempts(self, value: int) -> None:
        self.recovery.generated_recovery_attempts = value

    @property
    def generated_recovery_pending(self) -> bool:
        return self.recovery.generated_recovery_pending

    @generated_recovery_pending.setter
    def generated_recovery_pending(self, value: bool) -> None:
        self.recovery.generated_recovery_pending = value

    @property
    def generated_recovery_limit(self) -> int:
        return self.recovery.generated_recovery_limit

    @generated_recovery_limit.setter
    def generated_recovery_limit(self, value: int) -> None:
        self.recovery.generated_recovery_limit = value

    @property
    def generated_recovery_original(self) -> dict[str, Any] | None:
        return self.recovery.generated_recovery_original

    @generated_recovery_original.setter
    def generated_recovery_original(self, value: dict[str, Any] | None) -> None:
        self.recovery.generated_recovery_original = value

    @property
    def generated_recovery_retried(self) -> bool:
        return self.recovery.generated_recovery_retried

    @generated_recovery_retried.setter
    def generated_recovery_retried(self, value: bool) -> None:
        self.recovery.generated_recovery_retried = value

    @property
    def generated_recovery_retry_status(self) -> str:
        return self.recovery.generated_recovery_retry_status

    @generated_recovery_retry_status.setter
    def generated_recovery_retry_status(self, value: str) -> None:
        self.recovery.generated_recovery_retry_status = value

    @property
    def generated_recovery_retry_error(self) -> str | None:
        return self.recovery.generated_recovery_retry_error

    @generated_recovery_retry_error.setter
    def generated_recovery_retry_error(self, value: str | None) -> None:
        self.recovery.generated_recovery_retry_error = value

    @property
    def generated_recovery_repair_fingerprints(self) -> list[str]:
        return self.recovery.generated_recovery_repair_fingerprints

    @generated_recovery_repair_fingerprints.setter
    def generated_recovery_repair_fingerprints(self, value: list[str]) -> None:
        self.recovery.generated_recovery_repair_fingerprints = value

    @property
    def capability_needs(self) -> list[dict[str, Any]]:
        return self.discovery.capability_needs

    @capability_needs.setter
    def capability_needs(self, value: list[dict[str, Any]]) -> None:
        self.discovery.capability_needs = value

    @property
    def discovery_gaps(self) -> list[dict[str, Any]]:
        return self.discovery.discovery_gaps

    @discovery_gaps.setter
    def discovery_gaps(self, value: list[dict[str, Any]]) -> None:
        self.discovery.discovery_gaps = value

    @property
    def interpreter_failure_counts(self) -> dict[str, int]:
        return self.discovery.interpreter_failure_counts

    @property
    def capability_failure_counts(self) -> dict[str, int]:
        return self.discovery.capability_failure_counts

    @property
    def work_graph(self) -> TaskWorkGraph | None:
        return self.work.work_graph

    @work_graph.setter
    def work_graph(self, value: TaskWorkGraph | None) -> None:
        self.work.work_graph = value

    @property
    def work_evidence(self) -> list[WorkEvidence]:
        return self.work.work_evidence

    @work_evidence.setter
    def work_evidence(self, value: list[WorkEvidence]) -> None:
        self.work.work_evidence = value

    @property
    def elapsed_ms(self) -> int:
        return self.accounting.elapsed_ms


# --------------------------------------------------------------------------- #
# Message / result builders
# --------------------------------------------------------------------------- #


def _deny_result(suspended) -> CapabilityResultBlock:
    from athena.kernel.policy_context import deny_result

    return deny_result(suspended)


def _block_of(suspended) -> CapabilityCallBlock:
    req = getattr(suspended, "request", None)
    if req is None:
        return CapabilityCallBlock(call_id="", capability_id="", arguments={})
    return CapabilityCallBlock(
        call_id=getattr(req, "call_id", ""),
        capability_id=req.capability_id,
        arguments=dict(req.arguments or {}),
    )


def _json_fingerprint(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _fusion_candidate_payload(call: CapabilityCallBlock) -> tuple[list[Any], str] | None:
    """Return candidate proposals plus the model's recovery explanation."""
    if call.capability_id != "fusion":
        return None
    arguments = dict(call.arguments or {})
    operation = str(arguments.get("operation") or "")
    if operation == "run":
        proposal = arguments.get("proposal")
        return ([proposal] if isinstance(proposal, list) else []), str(
            arguments.get("changes_from_previous") or ""
        ).strip()
    if operation == "compare":
        proposals = arguments.get("proposals")
        return (
            [item for item in proposals if isinstance(item, list)]
            if isinstance(proposals, list)
            else [],
            str(arguments.get("changes_from_previous") or "").strip(),
        )
    return None


def _failed_proposal_fingerprints(records: list[dict[str, Any]]) -> set[str]:
    fingerprints: set[str] = set()
    for record in records:
        operation = record.get("failed_operation")
        if isinstance(operation, list):
            fingerprints.add(_json_fingerprint(operation))
    return fingerprints


def _recovery_hint(state: RunState) -> dict[str, Any]:
    record = state.speculative_failure_records[-1] if state.speculative_failure_records else {}
    remaining = max(state.speculative_recovery_limit - state.speculative_recovery_attempts, 0)
    budget = record.get("remaining_execution_budget")
    compact = {
        "failed_operation": record.get("failed_operation", []),
        "verification_results": record.get("verification_results", []),
        "violated_invariants": record.get("violated_invariants", []),
        "workspace_changes": record.get("workspace_changes", []),
        "remaining_execution_budget": budget,
    }
    return {
        "kind": "speculative_failure_recovery",
        "remaining_attempts": remaining,
        "failure": compact,
        "message": (
            "The previous Fusion candidate failed canonical verification. "
            "Use the structured failure evidence below. If a meaningful alternative "
            "remains, make exactly one materially different proposal and include a "
            "non-empty changes_from_previous explanation. Do not repeat the failed "
            "proposal. Stop if no meaningful alternative remains or the budget is "
            "exhausted. Fusion executes the proposal; the kernel owns this decision. "
            + json.dumps(compact, sort_keys=True, default=str)[:6000]
        ),
    }


def _generated_recovery_hint(state: RunState) -> dict[str, Any]:
    record = state.generated_recovery_records[-1] if state.generated_recovery_records else {}
    remaining = max(state.generated_recovery_limit - state.generated_recovery_attempts, 0)
    compact = {
        "target_capability_id": record.get("target_capability_id"),
        "failure_class": record.get("failure_class"),
        "recovery_action": record.get("recovery_action"),
        "evidence": record.get("evidence", {}),
    }
    return {
        "kind": "generated_tool_failure_recovery",
        "remaining_attempts": remaining,
        "failure": compact,
        "message": (
            "A generated capability failed in a source-repairable way. Use at most one "
            "bounded correction through the canonical synthesis capability with operation "
            "repair, capability_id equal to the target, and a complete repaired code "
            "payload. The synthesis capability will validate, re-admit, and preserve "
            "provenance. Do not repair dependency, environment, policy, or authority "
            "failures by rewriting source. Stop when the budget is exhausted."
        ),
    }


class AgentKernel:
    """The single authoritative reasoning loop (INV-001).

    Dependencies are injected; the kernel owns none of them (§16 MUST NOT).
    """

    def __init__(
        self,
        *,
        task_store: TaskStore,
        events: EventStore,
        task_manager: Any,
        messages: MessageStore,
        registry: ProviderRegistry,
        context_compiler: ContextCompiler,
        termination: TerminationEvaluator,
        model_sink=None,
        token_sink=None,
        dispatch_factory=None,
        budgets=None,
        cancellations=None,
        provider_usage_store=None,
        model_response_store=None,
        continuation_store=None,
        workflow_run_store=None,
        input_request_store=None,
        steering_store=None,
        parked_slot_wait_s: float = 300.0,
        router: "ModelRouter",
        interpreter=None,
        reality_coordinator: Any = None,
        secret_manager=None,
        workflow_store=None,
        workflow_fabric=None,
        workflow_runner: WorkflowRunner | None = None,
        checkpoint_manager: Any = None,
    ) -> None:
        self._task_store = task_store
        self._events = events
        self._messages = messages
        self._registry = registry
        # ONE routing authority: the service-owned router carries role
        # policies; the kernel never builds its own (P1-23, audit P0.1).
        # The router is REQUIRED — no implicit fallback construction. A
        # second construction site would fork the routing authority.
        if router is None:
            raise ValueError(
                "AgentKernel requires an injected ModelRouter "
                "(exactly one routing authority; construct it in the service)"
            )
        self._router = router
        self._checkpoint_manager = checkpoint_manager
        self._compiler = context_compiler
        self._termination = termination
        self._model_sink = model_sink
        self._token_sink = token_sink
        self._dispatch_factory = dispatch_factory
        self._provider_usage_store = provider_usage_store
        self._model_response_store = model_response_store
        self._continuation_store = continuation_store
        self._workflow_run_store = workflow_run_store
        # Operator-clarification continuation: a model-issued request_input
        # call parks the SAME task in WAITING_INPUT with the question durable;
        # the operator's answer resumes the identical task.
        self._input_request_store = input_request_store
        self._steering_store = steering_store
        # Worker slot release (P1-17): how long a parked wait (WAITING_INPUT,
        # WAITING_APPROVAL) may hold its worker coroutine. Past this, the run
        # returns with the task left in its paused status and the worker slot
        # is free; the durable continuation (open question / pending approval)
        # survives, and the resumer (provide_input / approve / startup
        # recovery) relaunches the task on a fresh worker.
        self._parked_slot_wait_s = max(float(parked_slot_wait_s), 0.0)
        self._parked_resource_releaser = None
        self._parked_resource_resumption_handler = None
        # Secret manager for runtime secrets supplied via request_input.
        self._secret_manager = secret_manager
        # Reality completion authority: intercepts terminal decisions to bind
        # acceptance evidence to an active candidate branch and promote only
        # proven reality.
        self._reality_coordinator = reality_coordinator
        self._workflow_runner = workflow_runner
        # Kernel-owned interpreter fusion hook (audit P0.2). The extension
        # itself carries no authority — it receives observations and returns
        # proposals; every subturn and every dispatch routes through the
        # kernel's own inference/dispatch paths. Opt-in: producers only
        # offer observations when the service wires the extension in.
        self._interpreter = interpreter
        self._budgets = budgets
        self._utility_model_semaphore = asyncio.Semaphore(4)
        self._lifecycle = TaskLifecycle(manager=task_manager)
        if budgets is not None:
            self._lifecycle.set_budget_tracker(budgets)
        if cancellations is not None:
            self._lifecycle.set_cancellation_manager(cancellations)

        self._runs: dict[str, RunState] = {}
        self._input_answers: dict[str, str] = {}
        # Durable terminal state is written by the lifecycle before the
        # kernel's final budget checkpoint runs.  Keep a process-local barrier
        # so callers that need a stable snapshot (forks, reviews) can wait for
        # the complete run boundary as well.
        self._completion_events: dict[str, asyncio.Event] = {}
        self._resume: dict[str, asyncio.Event] = {}
        self._resume_decision: dict[str, str] = {}
        # A resume event is only a wakeup hint.  ``_resume_armed`` tracks the
        # durable wait boundary so a notification racing with slot release can
        # tell the service whether a live waiter will consume it or whether a
        # fresh worker must be launched.  The per-task lock closes the final
        # timeout/notification handoff window.
        self._resume_armed: set[str] = set()
        self._resume_locks = ReferenceCountedKeyedLocks()
        # A durable input/approval wakeup may relaunch while the previous
        # parked run is still unwinding. Serialize entry per task so only one
        # kernel run can own the task at a time.
        self._run_locks = ReferenceCountedKeyedLocks()
        self._recovery_dispatch = RecoveryDispatchMechanism(
            emit=self._emit,
            update_metadata=self._task_store.update_metadata,
            candidate_payload=_fusion_candidate_payload,
            failed_fingerprints=_failed_proposal_fingerprints,
        )
        self._tool_input_corrections = ToolInputCorrectionMechanism()
        self._observation_dispatch = ObservationDispatchMechanism(self._offer_observation)
        self._steering_support = SteeringSupport(
            store=self._steering_store,
            messages=self._messages,
            emit=self._emit,
        )
        self._context_support = ContextSupport(
            compiler=self._compiler,
            messages=self._messages,
            runs=self._runs,
            emit=self._emit,
            recovery_hint=_recovery_hint,
            generated_recovery_hint=_generated_recovery_hint,
        )
        self._pack_hook_support = PackHookSupport(
            workflow_runner=self._workflow_runner,
            transition=self._transition,
            paused_result=self._paused_result,
            finalize=self._finalize,
        )
        self._generated_retry = GeneratedRetryMechanism(
            update_metadata=self._task_store.update_metadata,
            emit=self._emit,
        )
        # Ephemeral duplicate-append fast path only; durable message receipts
        # remain the correctness boundary across restarts.
        self._response_append_cache: set[str] = set()
        self._prefix_trackers: dict[tuple[str, str, str], Any] = {}

    def inference_ports(self) -> InferencePorts:
        """Compose the inference capability bundle for this kernel.

        Composed on each read from the kernel's *current* collaborators
        rather than snapshotted at construction: the kernel late-binds its
        budget tracker and operator/test seams replace individual ports, and
        a frozen bundle would silently keep serving the superseded
        authority.  Collaborators are read leniently so a partial kernel
        double degrades to "no such port" rather than failing construction."""
        return InferencePorts(
            router=cast("ModelRouter", getattr(self, "_router", None)),
            registry=getattr(self, "_registry", None),
            budgets=getattr(self, "_budgets", None),
            responses=getattr(self, "_model_response_store", None),
            provider_usage=getattr(self, "_provider_usage_store", None),
            events=getattr(self, "_events", None),
            token_sink=getattr(self, "_token_sink", None),
            model_sink=getattr(self, "_model_sink", None),
            fault_hook=getattr(self, "_inference_fault_point", None),
            cache_namespace_resolver=getattr(self, "_trusted_cache_namespace", None),
            prefix_trackers=getattr(self, "_prefix_trackers", None),
            utility_model_semaphore=getattr(self, "_utility_model_semaphore", None),
            compiler_owner=self,
            prefix_observer=getattr(self, "_observe_prefix", None),
        )

    def _inference_fault_point(self, name: str) -> Any:
        """Named fault-injection boundary for the inference attempt path.

        Adversarial tests install ``_inference_fault_injector`` to fail at
        exactly one provider/accounting boundary.  The broker observes it
        through the port bundle so an injection point cannot drift away from
        the attempt path it is supposed to interrupt.
        """
        hook = getattr(self, "_inference_fault_injector", None)
        if hook is None:
            return None
        return hook(name)

    def set_budget_tracker(self, budgets) -> None:
        # Late-bind the budget authority (construction-order tolerant, §19).
        self._budgets = budgets
        self._lifecycle.set_budget_tracker(budgets)

    def set_cancellation_manager(self, cancellations) -> None:
        # Late-bind the cancellation authority (construction-order tolerant, §20).
        self._lifecycle.set_cancellation_manager(cancellations)

    @property
    def lifecycle(self) -> TaskLifecycle:
        return self._lifecycle

    # ------------------------------------------------------------------ #
    # Public API
    # ------------------------------------------------------------------ #
    async def run_task(self, task_id: str) -> TaskResult:
        async with self._run_locks.lock(task_id):
            completion = self._completion_events.setdefault(task_id, asyncio.Event())
            completion.clear()
            task = await self._lifecycle.acquire(task_id)
            state = self._runs.get(task_id) or RunState(task)
            self._runs[task_id] = state
            begin_compute = getattr(self._budgets, "begin_compute", None)
            end_compute = getattr(self._budgets, "end_compute", None)
            compute_started = False
            try:
                if begin_compute is not None:
                    await begin_compute(task.id)
                    compute_started = True
                await self._bootstrap(task, state)
                if state.generated_recovery_retry_status in {"dispatching", "uncertain"}:
                    return await self._finalize(
                        task,
                        state,
                        TaskStatus.RECOVERY_REQUIRED,
                        "generated repair retry outcome is uncertain; recovery required before retry",
                    )
                invocation = (task.metadata or {}).get("_pack_hook_invocation")
                if invocation is not None:
                    return await self._run_pack_hook_workflow(task, state, invocation)
                return await self._loop(task, state)
            except BudgetStateUnavailable as exc:
                return await self._finalize(
                    task,
                    state,
                    TaskStatus.RECOVERY_REQUIRED,
                    f"budget state unavailable; recovery required: {exc}",
                )
            finally:
                if end_compute is not None and compute_started:
                    await end_compute(task.id)
                self._runs.pop(task_id, None)
                self._resume_armed.discard(task_id)
                completion.set()

    async def _run_pack_hook_workflow(
        self,
        task: TaskSpec,
        state: RunState,
        invocation: Mapping[str, Any],
    ) -> TaskResult:
        return await self._pack_hook_support.run(task, state, invocation)

    async def wait_for_completion(self, task_id: str, *, timeout: float | None = None) -> None:
        """Wait until the kernel has finished post-result cleanup for a run."""
        event = self._completion_events.get(task_id)
        if event is None:
            return
        if timeout is None:
            await event.wait()
        else:
            await asyncio.wait_for(event.wait(), timeout=max(float(timeout), 0.0))

    async def _bootstrap(self, task: TaskSpec, state: RunState) -> None:
        """Crash-recovery entry: an INTERRUPTED task may be resumed (BUILDSPEC
        §87-89); a task left QUEUED is promoted to RUNNING once we own it."""
        row = await self._task_store.get(task.id)
        status = TaskStatus(row["status"]) if row else None
        if status == TaskStatus.INTERRUPTED:
            await self._transition(task, TaskStatus.RUNNING)
        elif status == TaskStatus.QUEUED:
            await self._transition(task, TaskStatus.RUNNING)
        self._restore_generated_recovery(task, state)
        state.capability_needs = [
            dict(item)
            for item in (task.metadata or {}).get("_capability_needs", ())
            if isinstance(item, Mapping)
        ][-32:]
        state.discovery_gaps = [
            dict(item)
            for item in (task.metadata or {}).get("_discovery_gaps", ())
            if isinstance(item, Mapping)
        ][-32:]
        await self._restore_work_graph(task, state)

    async def _restore_work_graph(self, task: TaskSpec, state: RunState) -> None:
        """Hydrate or seed the durable work graph for this task."""
        if str((task.metadata or {}).get(WORK_CLASS_KEY) or "") != COMPLEX_CODING:
            state.work_graph = None
            return
        raw = (task.metadata or {}).get("_task_work_graph")
        resolver = evidence_resolver_for(getattr(self, "_checkpoint_manager", None))
        if isinstance(raw, Mapping):
            graph = TaskWorkGraph.from_record(dict(raw), evidence_resolver=resolver)
        else:
            graph = build_default_work_graph(task, evidence_resolver=resolver)
            await self._task_store.update_metadata(task.id, {"_task_work_graph": graph.to_record()})
        state.work_graph = graph
        await self._emit(
            "WorkGraphUpdated",
            {
                "graph": graph.to_record(),
                "digest": graph.digest(),
                "ready_nodes": [node.node_id for node in graph.ready_nodes()],
            },
            task,
        )

    def _restore_generated_recovery(self, task: TaskSpec, state: RunState) -> None:
        """Restore a pending generated repair without re-authorizing it."""
        metadata = task.metadata or {}
        if not metadata.get("generated_recovery_pending"):
            return
        record = metadata.get("generated_recovery")
        if not isinstance(record, Mapping) or not record.get("target_capability_id"):
            state.generated_recovery_pending = False
            return
        state.generated_recovery_records = [dict(record)]
        original = metadata.get("generated_recovery_original")
        state.generated_recovery_original = (
            dict(original) if isinstance(original, Mapping) else None
        )
        state.generated_recovery_retried = bool(metadata.get("generated_recovery_retried"))
        state.generated_recovery_retry_status = str(
            metadata.get("generated_recovery_retry_status") or "not_started"
        )
        state.generated_recovery_retry_error = metadata.get("generated_recovery_retry_error")
        state.generated_recovery_repair_fingerprints = [
            str(item) for item in (metadata.get("generated_recovery_repair_fingerprints") or ())
        ][-4:]
        state.generated_recovery_attempts = max(
            0, int(metadata.get("generated_recovery_attempts") or 0)
        )
        state.generated_recovery_limit = max(
            0, min(int(metadata.get("generated_recovery_limit") or 1), 2)
        )
        state.generated_recovery_pending = (
            state.generated_recovery_attempts < state.generated_recovery_limit
        )

    def cancel_task(self, task_id: str) -> None:
        """Hierarchical, idempotent cancellation (§20). Safe to call twice.

        Signals the per-run cancel token so the reasoning loop wakes immediately,
        marks the task cancelled on the CancellationManager (idempotent), and
        best-effort interrupts the active provider stream. The kernel remains the
        single finalizer: the terminal transition is done by the loop, so no
        duplicate status transition can race the final persist (§18, §86).
        """
        state = self._runs.get(task_id)
        if state is None or state.cancel.is_set():
            return
        state.cancel.set()
        cancellations = self._lifecycle.manager.cancellations
        if cancellations is not None:
            try:
                cancellations.set_token(task_id, "cancelled by kernel")
            except Exception as exc:  # rationale: boundary converts subordinate failure into observable recovery/fallback
                # P1-11: a cancellation bookkeeping failure can leave a token
                # un-set; operators must see why a task kept running.
                _bookkeeping_failure("cancellation token set", task_id, exc)
        if state.request_id and state.provider:
            try:
                provider = self._registry.provider_for(state.provider)
                asyncio.create_task(provider.cancel(state.request_id))
            except Exception as exc:  # rationale: boundary converts subordinate failure into observable recovery/fallback
                # P1-11: best-effort stream interrupt, but the miss is visible.
                _bookkeeping_failure("provider stream interrupt", task_id, exc)

    async def notify_approval_resolved(self, task_id: str, decision: str) -> bool:
        cancel_release = getattr(self, "_cancel_parked_resource_release", None)
        if callable(cancel_release):
            await cancel_release(task_id)
        self._resume_decision[task_id] = decision
        event = self._resume.setdefault(task_id, asyncio.Event())
        async with self._resume_locks.lock(task_id):
            armed = task_id in self._resume_armed
            event.set()
        return armed

    async def notify_input_provided(self, task_id: str, answer: str) -> bool:
        """Resume a WAITING_INPUT task with the operator's answer.

        The answer is already durably stored by ``InputRequestStore.resolve``
        (ANSWERED_PENDING_RESUME) before this wakeup fires. This method is
        therefore a non-authoritative fast path: the kernel reads the durable
        answer from the store on resume, so a crash between DB-write and
        wakeup cannot strand the task.
        """
        # The answer has already been committed by InputRequestStore.  Keep
        # plaintext out of process-local side channels; the durable row is the
        # authority and the event only reduces resume latency.
        cancel_release = getattr(self, "_cancel_parked_resource_release", None)
        if callable(cancel_release):
            await cancel_release(task_id)
        event = self._resume.setdefault(task_id, asyncio.Event())
        async with self._resume_locks.lock(task_id):
            armed = task_id in self._resume_armed
            event.set()
        return armed

    def _arm_resume_wait(self, task_id: str) -> None:
        """Arm one durable continuation boundary before publishing it.

        Clearing is legal only here, before the request/approval becomes
        externally actionable.  ``_park_wait`` must never clear the event:
        doing so after publication can erase a valid operator wakeup.
        """
        self._resume_armed.add(task_id)
        self._resume.setdefault(task_id, asyncio.Event()).clear()
        self._resume_decision.pop(task_id, None)

    def _resume_waiter_armed(self, task_id: str) -> bool:
        return task_id in self._resume_armed

    @staticmethod
    def _replay_policy_context(task) -> dict:
        from athena.kernel.policy_context import replay_policy_context

        return replay_policy_context(task)

    def _park_wait(self, task, state):
        return ContinuationCoordinator(self)._park_wait(task, state)

    def set_parked_resource_releaser(self, releaser) -> None:
        """Bind the service-owned parked-resource retention authority."""
        self._parked_resource_releaser = releaser

    def set_parked_resource_resumption_handler(self, handler) -> None:
        """Bind cancellation of a delayed parked-resource release."""
        self._parked_resource_resumption_handler = handler

    async def _cancel_parked_resource_release(self, task_id: str) -> None:
        handler = self._parked_resource_resumption_handler
        if not callable(handler):
            return
        try:
            result = handler(task_id)
            if inspect.isawaitable(result):
                await result
        except Exception as exc:  # parked cleanup is evidence, not a resume blocker  # rationale: boundary converts subordinate failure into observable recovery/fallback
            _logger.warning("parked resource release cancellation failed for %s: %s", task_id, exc)

    async def _release_parked_resources(self, task) -> None:
        releaser = self._parked_resource_releaser
        if not callable(releaser):
            return
        try:
            outcome = releaser(task.id)
            if inspect.isawaitable(outcome):
                await outcome
        except Exception as exc:  # parked cleanup is evidence, not a crash path  # rationale: boundary converts subordinate failure into observable recovery/fallback
            _logger.warning("parked resource release failed for %s: %s", task.id, exc)

    async def _paused_result(self, task, state, status: TaskStatus, reason: str) -> TaskResult:
        return await RunFinalizer(self)._paused_result(task, state, status, reason)

    def _consume_pending_input(self, task, state, request_id: str, args: dict | None = None):
        return ContinuationCoordinator(self)._consume_pending_input(task, state, request_id, args)

    def _input_request_path(self, task, state, response, input_calls):
        return ContinuationCoordinator(self)._input_request_path(task, state, response, input_calls)

    # ------------------------------------------------------------------ #
    # The loop — THE one reasoning loop (INV-001)
    # ------------------------------------------------------------------ #
    def _resume_paused_entry(self, task, state):
        return ContinuationCoordinator(self)._resume_paused_entry(task, state)

    async def _loop(self, task: TaskSpec, state: RunState) -> TaskResult:
        from athena.kernel.reasoning_loop import ReasoningLoop

        return await ReasoningLoop(self).run(task, state)

    # ------------------------------------------------------------------ #
    # Steps
    # ------------------------------------------------------------------ #
    async def _compile(
        self, task: TaskSpec, *, context_window: int | None = None
    ) -> CompiledContext:
        state = self._runs.get(task.id)
        if state is not None and state.work_graph is not None:
            # Selection is refreshed from the durable graph at every kernel
            # turn. This is state projection, not a second planner: only the
            # kernel invokes _activate_work_graph_node.
            await self._activate_next_work_graph_node(task, state)
        return await self._context_support.compile(task, context_window=context_window)

    async def _apply_pending_steering(self, task: TaskSpec) -> None:
        return await self._steering_support.apply(task)

    async def _select_model(
        self,
        task: TaskSpec,
        compiled: CompiledContext,
        *,
        state: RunState | None = None,
        exclude: frozenset[str | tuple[str, str]] = frozenset(),
        relax_context: bool = False,
    ) -> ModelSelection:
        return await InferenceBroker(self.inference_ports())._select_model(
            task, compiled, state=state, exclude=exclude, relax_context=relax_context
        )

    async def _invoke(
        self,
        task: TaskSpec,
        state: RunState,
        selection: ModelSelection,
        compiled: CompiledContext,
        *,
        inference_kind: str | None = None,
    ) -> ModelResponse:
        return await InferenceBroker(self.inference_ports())._invoke(
            task, state, selection, compiled, inference_kind=inference_kind
        )

    async def interpreter_subturn(self, *, context, system_prompt, user_prompt):
        """Broker ONE interpreter subturn through the single inference path.

        Reuses the same RunState and router, compiles auxiliary context only,
        and emits exactly one request/response pair. It does not append to the
        durable assistant history: it is a side read, not a turn.
        """
        return await run_interpreter_subturn(
            self, context=context, system_prompt=system_prompt, user_prompt=user_prompt
        )

    async def judge_subturn(
        self,
        *,
        task: TaskSpec,
        system_prompt: str,
        user_prompt: str,
    ) -> ModelResponse:
        """Broker one task-scoped acceptance-judge inference.

        Acceptance verification is auxiliary work, but it is still inference
        on behalf of a task. It therefore uses the task's active RunState when
        available, the normal router with the ``judge`` role, the normal
        provider usage store, and the normal cancellation/accounting path.
        The judge response is deliberately not appended as an assistant turn.
        """
        state = self._runs.get(task.id)
        if state is None:
            state = RunState(task)
        if state.cancel.is_set():
            raise RequestCancelled("judge subturn cancelled")
        role_policy = replace(task.model_policy, role="judge", require_tools=False)
        judge_task = replace(task, model_policy=role_policy)
        compiled = await self._compile_for_prompts(
            judge_task, system=system_prompt, user_prompt=user_prompt
        )
        selection = await self._select_model(judge_task, compiled)
        return await self._invoke(judge_task, state, selection, compiled)

    async def dispatch_interpreter_proposal(self, proposal, context):
        """Route an interpreter proposal through the CANONICAL dispatch path.

        A proposal carries no authority: it becomes a CapabilityCallBlock and
        rides the same dispatch shim the primary loop uses -- repair, policy,
        approval, execution, durable evidence. No special-cased interpreter
        execution lane exists.
        """
        if self._dispatch_factory is None:
            return None
        task = context.run_state.task
        call = interpreter_call_block(proposal)
        shim = self._dispatch_factory(task)
        await self._emit(
            "InterpreterProposalDispatched",
            {
                "capability_id": proposal.capability_id,
                "call_id": call.call_id,
                "rationale": proposal.rationale,
                "role": "interpreter",
            },
            task,
        )
        # Bind the producing subturn's identity for repair receipts. Provenance
        # is invocation state, not dispatcher state, so concurrent tasks cannot
        # overwrite each other's repair identity (P0).
        kwargs = bind_dispatch_kwargs(self, shim, context, {})
        return await shim.dispatch(task, [call], **kwargs)

    async def _offer_observation(self, task, state, observation) -> None:
        """Offer one observation to the interpreter extension and dispatch
        any proposal it returns through the canonical path.

        One observation → at most one subturn → at most one proposal →
        canonical dispatch. Failures are logged, never fatal to the primary
        loop (the result that triggered the observation is already durable).
        """

        context = InterpreterContext(
            task_id=task.id,
            session_id=task.session_id,
            run_state=state,
        )
        proposal = await self._interpreter.interpret(observation, context)
        if proposal is None:
            return
        if not proposal.is_executable():
            return
        await self.dispatch_interpreter_proposal(proposal, context)

    async def offer_body_observation(self, observation) -> bool:
        """External producers' entry into the interpreter path (P1-15).

        Terminal sessions, runtimes, and process trees announce ambient body
        state (large screen renders, debugger stops) as events; the service
        bridges those events here. The same rules as loop-side offers apply:
        the triggering policy decides whether the observation warrants a
        subturn, the offer is skipped when the task has no live run, the
        budget is exhausted, or no extension is wired. Returns whether an
        offer was actually made.
        """
        if self._interpreter is None:
            return False
        if not observation_warrants_subturn(observation):
            return False
        task_id = observation.task_id
        state = self._runs.get(task_id) if task_id else None
        if state is None or state.cancel.is_set():
            return False
        task = state.task
        budget = getattr(task, "resource_budget", None)
        if budget is not None and _budget_exhausted(state, budget):
            return False
        try:
            await self._offer_observation(task, state, observation)
        except Exception:  # noqa: BLE001 — fusion must not kill the producer
            _logger.warning(
                "interpreter fusion failed for %s observation",
                observation.kind,
                exc_info=True,
            )
            return False
        return True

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
        return await InferenceBroker(self.inference_ports()).utility_inference(
            system_prompt=system_prompt,
            user_prompt=user_prompt,
            role=role,
            task_id=task_id,
            session_id=session_id,
            metadata=metadata,
            budget_task_id=budget_task_id,
        )

    async def task_utility_inference(
        self,
        *,
        task: TaskSpec,
        system_prompt: str,
        user_prompt: str,
        role: str = "summarizer",
    ) -> str | None:
        """Run auxiliary inference through the active task's budget path."""
        state = self._runs.get(task.id)
        if state is None:
            return None
        role_policy = replace(task.model_policy, role=role, require_tools=False)
        scoped_task = replace(task, model_policy=role_policy)
        compiled = await self._compile_for_prompts(
            scoped_task, system=system_prompt, user_prompt=user_prompt
        )
        selection = await self._select_model(scoped_task, compiled)
        response = await self._invoke(scoped_task, state, selection, compiled)

        return (
            " ".join(
                block.text
                for block in response.blocks
                if isinstance(block, TextBlock) and block.text
            ).strip()
            or None
        )

    async def _compile_for_prompts(
        self, task: TaskSpec, *, system: str, user_prompt: str
    ) -> CompiledContext:
        """Compile a one-off prompt pair without touching durable history."""
        from athena.protocol.messages import Role

        user_message = Message(
            id=new_id("msg"),
            role=Role.USER,
            blocks=(TextBlock(text=user_prompt),),
            created_at=utcnow(),
            provenance=Provenance(
                source_type=SourceType.SYSTEM, trust=TrustClass.CONFIGURED_INSTRUCTION
            ),
        )
        return await self._compiler.compile(task, system=system, recent_messages=[user_message])

    def _inference_metadata(self, selection: ModelSelection) -> dict[str, Any]:
        return InferenceBroker(self.inference_ports())._inference_metadata(selection)

    async def _attempt_metadata(
        self, task: TaskSpec, compiled: CompiledContext, selection: ModelSelection
    ) -> dict[str, Any]:
        return await InferenceBroker(self.inference_ports())._attempt_metadata(
            task, compiled, selection
        )

    async def _observe_prefix(
        self, task: TaskSpec, compiled: CompiledContext, selection: ModelSelection
    ) -> dict[str, Any]:
        """The single kernel-owned prefix observation seam.

        Delegates to the broker's *mechanism*, not back through the port
        seam, so an installed observer cannot re-enter itself.
        """
        return await InferenceBroker(self.inference_ports()).observe_prefix(
            task, compiled, selection
        )

    def _trusted_cache_namespace(self, task: TaskSpec | None = None) -> str:
        """Return the service-owned cache partition, never caller metadata.

        ``cache_namespace`` is an ownership boundary. Public request metadata
        rejects that name; only the internal underscored form can carry a
        trusted override, and the normal path uses the compiler principal.
        """
        internal = None
        if task is not None:
            internal = (task.metadata or {}).get("_athena_cache_namespace")
        value = internal or getattr(self._compiler, "principal_id", DEFAULT_PRINCIPAL_ID)
        return str(value).strip() or DEFAULT_PRINCIPAL_ID

    def _replay_metadata(
        self,
        compiled: CompiledContext,
        selection: ModelSelection,
    ) -> dict[str, Any]:
        return InferenceBroker(self.inference_ports())._replay_metadata(compiled, selection)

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
        return await InferenceBroker(self.inference_ports())._consume(
            task,
            state,
            provider,
            request,
            estimator=estimator,
            request_fingerprint=request_fingerprint,
            attempt_id=attempt_id,
        )

    async def _relay_delta(self, task: TaskSpec, delta: ModelDelta) -> None:
        return await InferenceBroker(self.inference_ports())._relay_delta(task, delta)

    async def _record_speculative_failure(
        self, task: TaskSpec, state: RunState, result: CapabilityResultBlock
    ) -> bool:
        return await self._recovery_dispatch.record_speculative_failure(task, state, result)

    async def _record_generated_failure(
        self,
        task: TaskSpec,
        state: RunState,
        result: CapabilityResultBlock,
        call: CapabilityCallBlock | None = None,
    ) -> bool:
        return await self._recovery_dispatch.record_generated_failure(task, state, result, call)

    async def _validate_generated_recovery(
        self, task: TaskSpec, state: RunState, calls: list[CapabilityCallBlock]
    ) -> str | None:
        return await self._recovery_dispatch.validate_generated_recovery(task, state, calls)

    async def _retry_repaired_generated_operation(
        self,
        task: TaskSpec,
        state: RunState,
        results: tuple[CapabilityResultBlock, ...],
        shim: Any,
    ) -> DispatchResult | None:
        return await self._generated_retry.retry(
            task,
            state,
            results,
            shim.dispatch,
        )

    def _validate_speculative_recovery(
        self, state: RunState, calls: list[CapabilityCallBlock]
    ) -> str | None:
        return self._recovery_dispatch.validate_speculative_recovery(state, calls)

    async def _dispatch(self, task, state, response, calls):
        clarification = await intercept_clarification(self, task, state, response, calls)
        if clarification is not None:
            return clarification
        # Natural-language framing is never a semantic authorization boundary:
        # the kernel refuses a call because policy forbids it, the task
        # disabled tools, the capability is unavailable, the request is
        # malformed, or authority is absent — never because the objective's
        # surface grammar looked conversational. A turn compiled with zero
        # capability definitions should not normally produce a valid call; if
        # one arrives anyway, the dispatcher's policy path owns the refusal.
        if self._dispatch_factory is None:
            not_executed = [
                CapabilityResultBlock(
                    call_id=c.call_id,
                    capability_id=c.capability_id,
                    ok=False,
                    error="capability path disabled",
                )
                for c in calls
            ]
            await self._append_results(task, not_executed, calls=calls)
            return None

        recovery_error = self._validate_speculative_recovery(state, calls)
        generated_recovery_error = await self._validate_generated_recovery(task, state, calls)
        if generated_recovery_error is not None:
            recovery_error = recovery_error or generated_recovery_error
        if recovery_error is not None:
            rejected = [
                CapabilityResultBlock(
                    call_id=call.call_id,
                    capability_id=call.capability_id,
                    ok=False,
                    error=recovery_error,
                    metadata={
                        "diagnostic": {
                            "failure_class": "speculative_recovery_boundary",
                            "recovery_action": "stop",
                            "permitted_recovery": ["stop"],
                        }
                    },
                )
                for call in calls
            ]
            await self._append_results(task, rejected, calls=calls)
            await self._emit(
                "SpeculativeRecoveryStopped",
                {
                    "reason": recovery_error,
                    "rejections": state.speculative_recovery_rejections,
                },
                task,
            )
            return await self._finalize(task, state, TaskStatus.FAILED, recovery_error)

        # The dispatcher may create and publish an approval request before it
        # returns a SuspendedCall.  Arm the task's resume boundary before that
        # call so an operator decision cannot arrive into an unarmed window.
        self._arm_resume_wait(task.id)
        shim = self._dispatch_factory(task)
        # Bind the producing inference turn to repair receipts before any
        # capability request is translated or dispatched. Provenance travels
        # with this dispatch invocation, never as shared dispatcher state, so
        # concurrent tasks cannot contaminate each other's records (P0).
        outcome = await shim.dispatch(
            task,
            calls,
            runtime_remaining_s=self._remaining_runtime_seconds(task, state),
            provenance=DispatchProvenance(
                provider_profile_id=response.metadata.get(
                    "provider_profile_id", getattr(response, "provider", None)
                ),
                model_id=response.metadata.get("model_id", getattr(response, "model", None)),
                repair_mode=response.metadata.get("tool_repair_mode"),
            ),
        )

        if outcome.suspended:
            return await self._approval_path(task, state, outcome)

        repaired_retry = await self._retry_repaired_generated_operation(
            task,
            state,
            outcome.results,
            shim,
        )
        if repaired_retry is not None:
            if repaired_retry.suspended:
                return await self._approval_path(task, state, repaired_retry)
            await self._append_results(
                task,
                repaired_retry.results,
                calls=[],
            )
            outcome = repaired_retry

        await self._append_results(task, outcome.results, calls=calls)
        await self._record_capability_observations(task, state, outcome.results)
        recovery_reason = await self._recovery_dispatch.record_dispatch_failures(
            task, state, calls, outcome.results
        )
        if recovery_reason is not None:
            return await self._finalize(task, state, TaskStatus.FAILED, recovery_reason)
        await self._observation_dispatch.offer_one(
            task=task,
            state=state,
            results=outcome.results,
            offer_enabled=self._interpreter is not None,
        )
        max_cycles = int(response.metadata.get("max_tool_correction_cycles", 2))
        exhausted = self._tool_input_corrections.exhausted_capabilities(
            state,
            outcome.results,
            max_cycles=max_cycles,
        )
        if exhausted:
            await self._emit(
                "ToolInputCorrectionExhausted",
                {"capabilities": list(exhausted), "max_cycles": max_cycles},
                task,
            )
            return await self._finalize(
                task,
                state,
                TaskStatus.FAILED,
                "tool_input_invalid: correction budget exhausted",
            )
        return None

    async def _record_capability_observations(self, task, state, results) -> None:
        """Persist typed capability facts; only AgentKernel records the choice."""
        await record_capability_observations(self, task, state, results)

    async def _activate_next_work_graph_node(self, task, state) -> None:
        await activate_next_work_graph_node(self, task, state)

    async def _activate_work_graph_node(
        self,
        task,
        state,
        node_id: str,
        *,
        evidence: tuple[str, ...] = (),
    ) -> None:
        await activate_work_graph_node(self, task, state, node_id, evidence=evidence)

    async def _record_work_graph_execution_progress(self, task, state, result) -> None:
        await record_work_graph_execution_progress(self, task, state, result)

    async def _record_work_graph_observation(self, task, state, result) -> None:
        """Apply explicitly supplied milestone evidence to the durable graph."""
        await record_work_graph_observation(self, task, state, result)

    async def _verify_work_graph_on_complete(self, task, state, status) -> None:
        """Close the graph after canonical objective proof."""
        await verify_work_graph_on_complete(self, task, state, status)

    async def _reconcile_work_graph(self, task, state, status) -> Any:
        """Return the graph-supported terminal status for COMPLETE tasks (F2)."""
        from athena.kernel.work_graph_completion import reconcile_work_graph_on_complete

        reconciliation = await reconcile_work_graph_on_complete(task, state, status)
        return reconciliation.status

    def _approval_path(self, task, state, outcome: DispatchResult):
        return ContinuationCoordinator(self)._approval_path(task, state, outcome)

    # Durable-continuation mechanism (P1-10): bodies live in
    # :mod:`athena.kernel.continuations_coordinator`. Delegates bind the
    # coordinator per call against THIS instance — including bare test
    # namespaces — so every attribute access, patched or real, resolves
    # through the kernel exactly as when these bodies lived here.

    def _continuation_mechanism(self):
        return ContinuationCoordinator(self)

    async def _resume_workflow_parent(
        self,
        task,
        suspended=None,
        *,
        record: Any = None,
        shim: Any = None,
    ):
        return await ContinuationCoordinator(self)._resume_workflow_parent(
            task,
            suspended,
            record=record,
            shim=shim,
        )

    async def _reconcile_workflow_suspended(
        self, suspended, result, *, workspace_root: Any = None, workspace: Any = None
    ):
        return await ContinuationCoordinator(self)._reconcile_workflow_suspended(
            suspended, result, workspace_root=workspace_root, workspace=workspace
        )

    async def _mark_continuations_consumed(self, suspended):
        return await ContinuationCoordinator(self)._mark_continuations_consumed(suspended)

    async def _resume_durable_continuation(self, task):
        return await ContinuationCoordinator(self)._resume_durable_continuation(task)

    async def _reconcile_workflow_continuation(
        self, record, result, *, workspace_root: Any = None, workspace: Any = None
    ):
        return await ContinuationCoordinator(self)._reconcile_workflow_continuation(
            record, result, workspace_root=workspace_root, workspace=workspace
        )

    async def _consume_durable_call(self, call_id):
        return await ContinuationCoordinator(self)._consume_durable_call(call_id)

    async def _release_durable_call(self, call_id):
        return await ContinuationCoordinator(self)._release_durable_call(call_id)

    async def _scrub_input_answer(self, request_id, answer_ref):
        return await ContinuationCoordinator(self)._scrub_input_answer(request_id, answer_ref)

    async def _scrub_input_answer_impl(self, request_id, answer_ref):
        return await ContinuationCoordinator(self)._scrub_input_answer_impl(request_id, answer_ref)

    async def _finalize(self, task, state, status: TaskStatus, reason: str) -> TaskResult:
        return await RunFinalizer(self)._finalize(task, state, status, reason)

    async def _finalize_decision(self, task, state, decision: TerminationDecision) -> TaskResult:
        return await RunFinalizer(self)._finalize_decision(task, state, decision)

    async def _transition(self, task: TaskSpec, status: TaskStatus) -> None:
        # Delegated to TaskLifecycle/TaskManager (§16 MUST NOT: the kernel does
        # not own lifecycle/SQL; the manager validates, transitions, and emits).
        await self._lifecycle.transition(task.id, status)

    async def _emit(self, type_: str, payload: dict, task: TaskSpec) -> None:
        if self._events is None:
            return
        await self._events.append_event(
            type_,
            dict(payload),
            task_id=task.id,
            session_id=task.session_id,
        )

    def _deadline_passed(self, task: TaskSpec) -> bool:
        deadline = task.deadline
        return deadline is not None and utcnow() >= deadline

    @staticmethod
    def _remaining_runtime_seconds(task: TaskSpec, state: RunState) -> float | None:
        from athena.kernel.policy_context import remaining_runtime_seconds

        return remaining_runtime_seconds(task, state)

    async def _refresh_runtime_budget(self, task: TaskSpec, state: RunState) -> None:
        """Refresh the root-aware active-compute ceiling before each turn."""
        if self._budgets is None:
            return
        remaining = await self._budgets.remaining(task.id)
        wall_remaining = remaining.get("wall_time_s")
        state.budget_wall_time_remaining_s = (
            float(wall_remaining) if wall_remaining is not None else None
        )
        state.budget_wall_time_checkpoint_s = state.elapsed_ms / 1000

    async def _append_response(self, task: TaskSpec, response: ModelResponse) -> None:
        if response.request_id and response.request_id in self._response_append_cache:
            return
        message = _assistant_message(task, response)
        appended = await self._append_assistant_message(message)
        if not appended:
            if response.request_id:
                self._response_append_cache.add(response.request_id)
            return
        await self._emit(
            "TaskMessage",
            {
                "message_id": message.id,
                "role": message.role.value,
                "text": message.conversation_text(),
            },
            task,
        )
        if response.request_id:
            self._response_append_cache.add(response.request_id)

    async def _append_assistant_message(self, message: Message) -> bool:
        """Persist an assistant response through the durable replay boundary."""
        append_idempotent = getattr(self._messages, "append_idempotent", None)
        if append_idempotent is not None:
            result = bool(await append_idempotent(message))
            receipt = (message.metadata or {}).get("inference_receipt") or {}
            provider_metadata = receipt.get("provider_metadata") or {}
            attempt_id = provider_metadata.get("inference_attempt_id")
            hook = getattr(self, "_inference_fault_injector", None)
            if result and hook is not None:
                value = hook("assistant-message-append")
                if inspect.isawaitable(value):
                    await value
            if attempt_id and self._model_response_store is not None:
                await self._model_response_store.mark_assistant_appended(str(attempt_id))
            return result
        # Narrow compatibility path for test doubles and legacy adapters.
        await self._messages.append(message)
        return True

    async def _append_final_response(self, task: TaskSpec, response: ModelResponse) -> None:
        return await RunFinalizer(self)._append_final_response(task, response)

    async def _append_results(self, task: TaskSpec, blocks, *, calls=()) -> None:
        return await RunFinalizer(self)._append_results(task, blocks, calls=calls)

    async def _maybe_await(self, value) -> None:
        if inspect.isawaitable(value):
            await value


# --------------------------------------------------------------------------- #
# Module helpers
# --------------------------------------------------------------------------- #


def _compiled_work_evidence(compiled: CompiledContext, task_id: str) -> list[WorkEvidence]:
    evidence: list[WorkEvidence] = []
    for message in compiled.messages:
        metadata = getattr(message, "metadata", {}) or {}
        recorded_task = metadata.get("task_id")
        if recorded_task is not None and str(recorded_task) != str(task_id):
            continue
        for block in getattr(message, "blocks", ()):
            if not isinstance(block, CapabilityResultBlock):
                continue
            item = result_qualifies_as_work_evidence(block)
            if item is not None and item.call_id not in {entry.call_id for entry in evidence}:
                evidence.append(item)
    return evidence


# Compatibility for integrations that imported the old private helper.
def _compiled_has_observed_work(compiled: CompiledContext, task_id: str) -> bool:
    return bool(_compiled_work_evidence(compiled, task_id))


def _budget_exhausted(state: RunState, budget: ResourceBudget) -> bool:
    if budget.max_agent_iterations and state.iterations >= budget.max_agent_iterations:
        return True
    if budget.max_input_tokens is not None and state.input_tokens >= budget.max_input_tokens:
        return True
    if budget.max_output_tokens is not None and state.output_tokens >= budget.max_output_tokens:
        return True
    if budget.max_cost_usd is not None and state.cost >= budget.max_cost_usd:
        return True
    wall_remaining = getattr(state, "budget_wall_time_remaining_s", None)
    if wall_remaining is not None:
        if wall_remaining <= 0:
            return True
    elif budget.max_wall_time is not None:
        if state.elapsed_ms >= int(budget.max_wall_time.total_seconds() * 1000):
            return True
    return False


def _is_retryable(exc: ProviderError) -> bool:
    return bool(getattr(exc, "retryable", False))


def _denied_result_withcall(call_id, capability_id) -> CapabilityResultBlock:
    return CapabilityResultBlock(
        call_id=call_id,
        capability_id=capability_id,
        ok=False,
        error="denied: approval not granted",
    )
