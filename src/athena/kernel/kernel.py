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
from typing import TYPE_CHECKING, Any, Mapping

from athena.concurrency import ReferenceCountedKeyedLocks
from athena.context.compiler import CompiledContext, ContextCompiler
from athena.models.registry import ProviderRegistry
from athena.models.tokens import ModelTokenEstimator
from athena.models.router import (
    ModelSelection,
)
from athena.protocol.capabilities import DispatchProvenance
from athena.protocol.context import SubstantiveStrain
from dataclasses import replace as dataclass_replace
from athena.protocol.errors import (
    ProviderError,
    RequestCancelled,
)
from athena.protocol.ids import new_id
from athena.protocol.messages import (
    CapabilityCallBlock,
    CapabilityResultBlock,
    ContentBlock,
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
    ModelPolicy,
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
from athena.kernel.messages import assistant_message as _assistant_message
from athena.kernel.run_finalizer import RunFinalizer
from athena.kernel.continuations_coordinator import (
    ContinuationCoordinator,
)
from athena.kernel.recovery_dispatch import RecoveryDispatchMechanism
from athena.kernel.steering_support import SteeringSupport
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

# Hard process-wide safety ceiling; task/role policy may narrow this further.
_FALLBACK_ATTEMPTS = 8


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


class _ResultTextBlock(CapabilityResultBlock):
    """Text-capable view of a capability-result block.

    The foundation ``Message.text()`` (``athena.protocol.messages``) reads
    ``block.text`` on blocks typed as ``CapabilityResultBlock``, but that type
    exposes ``output``, not ``text``. This subclass bridges the gap so stored
    capability results can be compiled back into context (flagged in report).
    """

    @property
    def text(self) -> str:
        return self.output or self.error or ""


class _CallTextBlock(CapabilityCallBlock):
    """Text-capable view of a capability-call block (see ``_ResultTextBlock``)."""

    @property
    def text(self) -> str:
        return f"[capability:{self.capability_id}]"


def _textable_messages(messages) -> list[Message]:
    """Return messages whose capability blocks expose ``.text``, transaction-safe.

    Kept entirely within the kernel so the reasoning loop is not coupled to the
    foundation ``Message.text`` implementation (flagged in report).
    """
    out: list[Message] = []
    for msg in messages:
        blocks: list[ContentBlock] = []
        changed = False
        for b in msg.blocks:
            if isinstance(b, CapabilityResultBlock) and not isinstance(b, _ResultTextBlock):
                blocks.append(
                    _ResultTextBlock(
                        call_id=b.call_id,
                        capability_id=b.capability_id,
                        ok=b.ok,
                        output=b.output,
                        error=b.error,
                        metadata=b.metadata,
                        ref_uri=b.ref_uri,
                    )
                )
                changed = True
            elif isinstance(b, CapabilityCallBlock) and not isinstance(b, _CallTextBlock):
                blocks.append(
                    _CallTextBlock(
                        call_id=b.call_id,
                        capability_id=b.capability_id,
                        arguments=dict(b.arguments or {}),
                        candidate=b.candidate,
                    )
                )
                changed = True
            else:
                blocks.append(b)
        if changed:
            out.append(
                Message(
                    id=msg.id,
                    role=msg.role,
                    blocks=tuple(blocks),
                    created_at=msg.created_at,
                    provenance=msg.provenance,
                    metadata=dict(msg.metadata or {}),
                )
            )
        else:
            out.append(msg)
    return out


@dataclass
class RunState:
    """Per-``run_task`` accounting + cancellation token (rolled into one)."""

    task: TaskSpec
    start: datetime = field(default_factory=utcnow)
    cancel: asyncio.Event = field(default_factory=asyncio.Event)
    iterations: int = 0
    model_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cost: Decimal = field(default_factory=Decimal)
    cost_known: bool = True
    request_id: str | None = None
    provider: str | None = None
    inference_attempt_id: str | None = None
    budget_wall_time_remaining_s: float | None = None
    budget_wall_time_checkpoint_s: float = 0.0
    tool_correction_counts: dict[str, int] = field(default_factory=dict)
    # Consecutive failed results per capability, feeding the interpreter's
    # REPEATED_FAILURE trigger (P1-13). Distinct from tool_correction_counts:
    # that one counts input-shape corrections the repair loop handles; this
    # counts every failed result after the normal path has run.
    interpreter_failure_counts: dict[str, int] = field(default_factory=dict)
    capability_failure_counts: dict[str, int] = field(default_factory=dict)
    work_evidence: list[WorkEvidence] = field(default_factory=list)
    # Fusion supplies evidence; this state records the kernel-owned recovery
    # boundary.  It is deliberately bounded and does not construct proposals.
    speculative_failure_records: list[dict[str, Any]] = field(default_factory=list)
    speculative_recovery_attempts: int = 0
    speculative_recovery_rejections: int = 0
    speculative_recovery_pending: bool = False
    speculative_recovery_limit: int = 1
    generated_recovery_records: list[dict[str, Any]] = field(default_factory=list)
    generated_recovery_attempts: int = 0
    generated_recovery_pending: bool = False
    generated_recovery_limit: int = 1
    generated_recovery_original: dict[str, Any] | None = None
    generated_recovery_retried: bool = False
    generated_recovery_retry_status: str = "not_started"
    generated_recovery_retry_error: str | None = None
    generated_recovery_repair_fingerprints: list[str] = field(default_factory=list)
    capability_needs: list[dict[str, Any]] = field(default_factory=list)
    discovery_gaps: list[dict[str, Any]] = field(default_factory=list)
    work_graph: TaskWorkGraph | None = None
    substantive_strain: SubstantiveStrain = field(default_factory=SubstantiveStrain)
    model_escalation: dict[str, Any] | None = None
    model_escalation_outcome_emitted: bool = False

    def __post_init__(self) -> None:
        raw_limit = (self.task.metadata or {}).get("speculation_recovery_attempts", 1)
        try:
            limit = int(raw_limit)
        except (TypeError, ValueError):
            limit = 1
        # A task may narrow the bound, but no request can turn this into an
        # unbounded autonomous loop.
        self.speculative_recovery_limit = max(0, min(limit, 2))
        raw_generated_limit = (self.task.metadata or {}).get("generated_recovery_attempts", 1)
        try:
            generated_limit = int(raw_generated_limit)
        except (TypeError, ValueError):
            generated_limit = 1
        self.generated_recovery_limit = max(0, min(generated_limit, 2))

    @property
    def elapsed_ms(self) -> int:
        return int((utcnow() - self.start).total_seconds() * 1000)


# Tool-input corrections tolerated before the quality floor escalates one
# tier (P1-16): repeated malformed tool calls are a model-capability signal,
# not a prompt problem.
_QUALITY_ESCALATION_THRESHOLD = 2

# Escalation is one tier per threshold crossing, capped at FRONTIER (the
# ladder's top). "escalated" floors never retreat within the run: a run that
# needed a stronger model keeps it.
_ESCALATION_STEP = 1


def _escalated_quality_floor(policy: ModelPolicy, state: RunState | None) -> ModelPolicy:
    """Raise the policy's quality floor when the run shows correction strain.

    Escalation only ever NARROWS the candidate set one declared tier at a
    time, and only when at least one registered model could be affected —
    with no tier declarations anywhere, this is a no-op and routing is
    unchanged. The task policy object is never mutated (frozen dataclass).
    """
    from dataclasses import replace as _dc_replace

    from athena.protocol.models import ModelQualityTier

    base = getattr(policy, "min_quality_tier", None)
    total_corrections = 0
    substantive_score = 0
    if state is not None:
        counts = getattr(state, "tool_correction_counts", None)
        if isinstance(counts, dict):
            total_corrections = sum(int(v) for v in counts.values())
        strain = getattr(state, "substantive_strain", None)
        if isinstance(strain, SubstantiveStrain):
            substantive_score = strain.score
    if (
        total_corrections < _QUALITY_ESCALATION_THRESHOLD
        and substantive_score < _QUALITY_ESCALATION_THRESHOLD
    ):
        return policy
    steps = min(
        max(
            total_corrections // _QUALITY_ESCALATION_THRESHOLD,
            substantive_score // _QUALITY_ESCALATION_THRESHOLD,
        ),
        2,
    )
    try:
        current = (
            ModelQualityTier(str(base))
            if base
            else ModelQualityTier.ECONOMY  # undeclared base: escalate from the bottom
        )
    except ValueError:
        current = ModelQualityTier.ECONOMY
    rank = min(current.rank + steps * _ESCALATION_STEP, ModelQualityTier.FRONTIER.rank)
    if rank <= current.rank:
        return policy  # base already at (or above) the escalation ceiling
    for tier in ModelQualityTier:
        if tier.rank == rank:
            return _dc_replace(policy, min_quality_tier=tier.value)
    return policy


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
            textable_messages=_textable_messages,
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
        work_class = str((task.metadata or {}).get("_athena_work_class") or "")
        if work_class != "complex_coding":
            state.work_graph = None
            return
        raw = (task.metadata or {}).get("_task_work_graph")
        checkpoint_manager = getattr(self, "_checkpoint_manager", None)
        evidence_resolver = None
        if checkpoint_manager is not None:
            from athena.causal.checkpoint import CheckpointEvidenceResolution

            evidence_resolver = CheckpointEvidenceResolution(checkpoint_manager)
        if isinstance(raw, Mapping):
            graph = TaskWorkGraph.from_record(dict(raw), evidence_resolver=evidence_resolver)
        else:
            graph = TaskWorkGraph(task.id, evidence_resolver=evidence_resolver)
            graph.initialize(
                objective=task.objective,
                acceptance_criteria=tuple(
                    criterion.id for criterion in task.acceptance_criteria if criterion.required
                ),
            )
            graph.add_milestone(
                "architecture",
                title="discover architecture, dependencies, and affected subsystems",
                acceptance_criteria=("affected subsystems and dependency edges are identified",),
            )
            graph.add_milestone(
                "baseline",
                title="establish current behavior and misleading-failure baseline",
                dependencies=("architecture",),
                acceptance_criteria=("baseline behavior and uncertainty are recorded",),
            )
            graph.add_milestone(
                "implementation",
                title="implement the materially changed hypothesis",
                dependencies=("baseline",),
                acceptance_criteria=("all required implementation milestones are proven",),
            )
            graph.add_milestone(
                "verification",
                title="verify objective obligations and checkpoint the candidate",
                dependencies=("implementation",),
                acceptance_criteria=("independent objective proof is available",),
            )
            await self._task_store.update_metadata(
                task.id,
                {"_task_work_graph": graph.to_record()},
            )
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
        return await InferenceBroker(self)._select_model(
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
        return await InferenceBroker(self)._invoke(
            task, state, selection, compiled, inference_kind=inference_kind
        )

    async def interpreter_subturn(
        self,
        *,
        context: "InterpreterContext",
        system_prompt: str,
        user_prompt: str,
    ):
        """Broker ONE interpreter subturn through the single inference path.

        The InterpreterExtension calls this; the kernel remains the only
        component that selects a model, opens a provider request, or meters
        usage. The subturn:

        * reuses the SAME RunState (model_calls / tokens / cost / cancel),
        * routes through the SAME ModelRouter with role "interpreter",
        * emits exactly ONE ModelRequestStarted/Completed pair (P1-8) via
          ``_invoke``'s single lifecycle path, tagged role="interpreter" and
          inference_kind="interpreter" so `athena inspect` shows it as its
          own row without double-counting inference boundaries,
        * compiles AUXILIARY context (P1-14): system instruction + task
          objective + the bounded observation. No skills, memory, research,
          project blocks, transcript, or capability tool schema — an
          interpreter subturn interprets the given observation; it does not
          mine the context corpus or act through a tool surface,
        * does NOT append to the durable assistant history — an interpreter
          subturn is a side read, not a conversational turn (its proposal,
          if any, is dispatched and its results land in the transcript the
          normal way).
        """
        from dataclasses import replace as _dc_replace

        if context.cancel_requested():
            raise RequestCancelled("interpreter subturn cancelled")
        task = context.run_state.task
        state = context.run_state
        role_policy = _dc_replace(task.model_policy, role="interpreter")
        subturn_task = _dc_replace(task, model_policy=role_policy)
        compiled = await self._compiler.compile_auxiliary(
            subturn_task, system=system_prompt, observation=user_prompt
        )
        selection = await self._select_model(subturn_task, compiled)
        return await self._invoke(
            subturn_task, state, selection, compiled, inference_kind="interpreter"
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

    async def dispatch_interpreter_proposal(
        self,
        proposal: "InterpreterProposal",
        context: "InterpreterContext",
    ) -> "DispatchResult | None":
        """Route an interpreter proposal through the CANONICAL dispatch path.

        A proposal carries no authority: it becomes a CapabilityCallBlock and
        rides the same dispatch shim the primary loop uses — repair →
        policy → approval → execution → durable evidence. No special-cased
        interpreter execution lane exists.
        """
        if self._dispatch_factory is None:
            return None
        task = context.run_state.task
        call = CapabilityCallBlock(
            call_id=new_id("call"),
            capability_id=proposal.capability_id,
            arguments=dict(proposal.arguments or {}),
        )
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
        # Bind the producing subturn's identity for repair receipts, exactly
        # as the primary dispatch path does (kernel._dispatch). RunState.provider
        # is set by _invoke for the most recent inference — which, at this
        # point, is the interpreter subturn that produced the proposal.
        # Provenance is invocation state, not dispatcher state, so concurrent
        # tasks cannot overwrite each other's repair identity (P0).
        dispatch_kwargs: dict[str, float | None | DispatchProvenance] = {}
        if "runtime_remaining_s" in inspect.signature(shim.dispatch).parameters:
            dispatch_kwargs["runtime_remaining_s"] = self._remaining_runtime_seconds(
                task, context.run_state
            )
        if "provenance" in inspect.signature(shim.dispatch).parameters:
            dispatch_kwargs["provenance"] = DispatchProvenance(
                provider_profile_id=context.run_state.provider,
                model_id=None,
                repair_mode=None,
            )
        return await shim.dispatch(task, [call], **dispatch_kwargs)

    async def _offer_observation(self, task, state, observation) -> None:
        """Offer one observation to the interpreter extension and dispatch
        any proposal it returns through the canonical path.

        One observation → at most one subturn → at most one proposal →
        canonical dispatch. Failures are logged, never fatal to the primary
        loop (the result that triggered the observation is already durable).
        """
        from athena.interpreter.context import InterpreterContext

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
        return await InferenceBroker(self).utility_inference(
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
        return InferenceBroker(self)._inference_metadata(selection)

    async def _attempt_metadata(
        self, task: TaskSpec, compiled: CompiledContext, selection: ModelSelection
    ) -> dict[str, Any]:
        return await InferenceBroker(self)._attempt_metadata(task, compiled, selection)

    async def _observe_prefix(
        self, task: TaskSpec, compiled: CompiledContext, selection: ModelSelection
    ) -> dict[str, Any]:
        return await InferenceBroker(self)._observe_prefix(task, compiled, selection)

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
        return InferenceBroker(self)._replay_metadata(compiled, selection)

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
        return await InferenceBroker(self)._consume(
            task,
            state,
            provider,
            request,
            estimator=estimator,
            request_fingerprint=request_fingerprint,
            attempt_id=attempt_id,
        )

    async def _relay_delta(self, task: TaskSpec, delta: ModelDelta) -> None:
        return await InferenceBroker(self)._relay_delta(task, delta)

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
        # A model-issued clarification request is kernel-owned, not a capability
        # execution: intercept it before the dispatcher so the task can park in
        # WAITING_INPUT even when the turn compiled no other tools.
        input_calls = [c for c in calls if c.capability_id == "request_input"]
        if input_calls:
            # Every model-issued tool call must receive exactly one result.
            # When request_input co-occurs with other calls, the clarification
            # wins the turn: the other calls are not executed and each gets a
            # deterministic "suspended for operator clarification" result.
            # This prevents silently dropping call IDs.
            other_calls = [c for c in calls if c not in input_calls]
            if other_calls:
                suspended = [
                    CapabilityResultBlock(
                        call_id=c.call_id,
                        capability_id=c.capability_id,
                        ok=False,
                        error="not executed: turn suspended for operator clarification",
                    )
                    for c in other_calls
                ]
                await self._append_results(task, suspended, calls=other_calls)
            return await self._input_request_path(task, state, response, input_calls)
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
        dispatch_kwargs: dict[str, float | None | DispatchProvenance] = {}
        if "runtime_remaining_s" in inspect.signature(shim.dispatch).parameters:
            dispatch_kwargs["runtime_remaining_s"] = self._remaining_runtime_seconds(task, state)
        if "provenance" in inspect.signature(shim.dispatch).parameters:
            dispatch_kwargs["provenance"] = DispatchProvenance(
                provider_profile_id=response.metadata.get("provider_profile_id", response.provider),
                model_id=response.metadata.get("model_id", response.model),
                repair_mode=response.metadata.get("tool_repair_mode"),
            )
        outcome = await shim.dispatch(task, calls, **dispatch_kwargs)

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
        exhausted_recovery = False
        for result in outcome.results:
            if isinstance(result, CapabilityResultBlock) and result.capability_id == "fusion":
                recorded = await self._record_speculative_failure(task, state, result)
                exhausted_recovery = exhausted_recovery or (
                    recorded
                    and state.speculative_recovery_attempts >= state.speculative_recovery_limit
                )
            if isinstance(result, CapabilityResultBlock) and result.capability_id.startswith(
                "synth_"
            ):
                original_call = next(
                    (call for call in calls if call.call_id == result.call_id),
                    None,
                )
                recorded = await self._record_generated_failure(task, state, result, original_call)
                exhausted_recovery = exhausted_recovery or (
                    recorded and state.generated_recovery_attempts >= state.generated_recovery_limit
                )
        if exhausted_recovery:
            await self._emit(
                "SpeculativeRecoveryStopped",
                {
                    "reason": "bounded recovery produced another failed candidate",
                    "attempts": max(
                        state.speculative_recovery_attempts,
                        state.generated_recovery_attempts,
                    ),
                },
                task,
            )
            return await self._finalize(
                task,
                state,
                TaskStatus.FAILED,
                "bounded recovery produced another failed candidate",
            )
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
        gaps = {
            str(item.get("required_capability") or ""): dict(item) for item in state.discovery_gaps
        }
        needs = {str(item.get("need_id") or ""): dict(item) for item in state.capability_needs}
        for result in results:
            if not isinstance(result, CapabilityResultBlock):
                continue
            metadata = dict(result.metadata or {})
            for failure in metadata.get("preflight_failures") or ():
                if not isinstance(failure, Mapping) or failure.get("code") != "unknown_capability":
                    continue
                capability_id = str(failure.get("capability_id") or result.capability_id)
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
                    old,
                    successful_turns=old.successful_turns + 1,
                )
                await self._record_work_graph_observation(task, state, result)
                await self._record_work_graph_execution_progress(task, state, result)
                continue
            failures = state.capability_failure_counts
            failures[result.capability_id] = failures.get(result.capability_id, 0) + 1
            if failures[result.capability_id] >= 2:
                need_id = f"need:repeated_failure:{result.capability_id}"
                needs[need_id] = {
                    "need_id": need_id,
                    "kind": "repeated_failure",
                    "description": "selected capability repeatedly failed",
                    "required_capability": result.capability_id,
                    "evidence": [
                        f"failure_count:{failures[result.capability_id]}",
                        f"call:{result.call_id}",
                    ],
                }
                old = state.substantive_strain
                state.substantive_strain = dataclass_replace(
                    old,
                    repeated_failures=old.repeated_failures + 1,
                )
            await self._record_work_graph_observation(task, state, result)
            await self._record_work_graph_execution_progress(task, state, result)
        state.discovery_gaps = list(gaps.values())[-32:]
        state.capability_needs = list(needs.values())[-32:]
        await self._task_store.update_metadata(
            task.id,
            {
                "_discovery_gaps": state.discovery_gaps,
                "_capability_needs": state.capability_needs,
            },
        )

    async def _activate_next_work_graph_node(self, task, state) -> None:
        graph = state.work_graph
        if graph is None:
            return
        ready = graph.ready_nodes()
        if not ready:
            return
        node = ready[0]
        if node.activated:
            return
        await self._activate_work_graph_node(
            task,
            state,
            node.node_id,
            evidence=(
                f"kernel-selected:{node.node_id}",
                f"dependencies:{','.join(node.dependencies)}",
            ),
        )

    async def _activate_work_graph_node(
        self,
        task,
        state,
        node_id: str,
        *,
        evidence: tuple[str, ...] = (),
    ) -> None:
        """Record a kernel-selected milestone without claiming verification."""
        graph = state.work_graph
        if graph is None or node_id not in graph.nodes:
            return
        try:
            graph.activate(node_id, evidence=tuple(f"service:{item}" for item in evidence))
        except (KeyError, TypeError, ValueError) as exc:
            _logger.warning("invalid work graph activation ignored: %s", exc)
            return
        await self._task_store.update_metadata(task.id, {"_task_work_graph": graph.to_record()})
        await self._emit(
            "WorkGraphUpdated",
            {
                "graph": graph.to_record(),
                "digest": graph.digest(),
                "node_id": node_id,
                "status": graph.nodes[node_id].status,
            },
            task,
        )

    async def _record_work_graph_execution_progress(self, task, state, result) -> None:
        """Advance the active milestone from a governed successful result.

        This is progress evidence, never objective completion. The kernel's
        termination gate decides whether the active milestone may become
        VERIFIED after required acceptance criteria pass.
        """
        graph = state.work_graph
        if graph is None or not result.ok:
            return
        active = next(
            (
                node
                for node in graph.nodes.values()
                if node.kind == "milestone" and node.status == "IN_PROGRESS"
            ),
            None,
        )
        if active is None:
            return
        evidence = (f"service:capability_result:{result.call_id}:{result.capability_id}",)
        try:
            graph.update(active.node_id, status="IN_PROGRESS", evidence=evidence)
        except (KeyError, TypeError, ValueError) as exc:
            _logger.warning("work graph execution progress ignored: %s", exc)
            return
        await self._task_store.update_metadata(
            task.id,
            {"_task_work_graph": graph.to_record()},
        )
        await self._emit(
            "WorkGraphUpdated",
            {
                "graph": graph.to_record(),
                "digest": graph.digest(),
                "node_id": active.node_id,
                "status": "IN_PROGRESS",
                "evidence": list(evidence),
            },
            task,
        )

    async def _record_work_graph_observation(self, task, state, result) -> None:
        """Apply explicitly supplied milestone evidence to the durable graph."""
        graph = state.work_graph
        metadata = dict(result.metadata or {})
        observation = metadata.get("work_graph")
        if graph is None or not isinstance(observation, Mapping):
            return
        node_id = str(observation.get("node_id") or "")
        status = str(observation.get("status") or "")
        if node_id not in graph.nodes or status not in {
            "PENDING",
            "IN_PROGRESS",
            "VERIFIED",
            "FAILED",
            "BLOCKED",
        }:
            return
        raw_evidence = observation.get("evidence")
        if not isinstance(raw_evidence, (list, tuple)) or not all(
            str(item).startswith("service:") for item in raw_evidence
        ):
            return
        evidence = tuple(str(item) for item in raw_evidence)
        if status == "VERIFIED" and not result.ok:
            return
        node = graph.nodes[node_id]
        if status == "VERIFIED" and not node.activated:
            return
        checkpoint_id = None
        checkpoint = None
        if status == "VERIFIED":
            if node.checkpoint_id:
                checkpoint_id = node.checkpoint_id
            elif (
                getattr(self, "_checkpoint_manager", None) is not None
                and getattr(task, "workspace", None) is not None
            ):
                try:
                    checkpoint = await self._checkpoint_manager.capture(
                        task_id=task.id,
                        workspace_root=task.workspace.root,
                        label=f"work-graph:{task.id}:{node_id}",
                        metadata={
                            "kind": "verified_work_milestone",
                            "task_id": task.id,
                            "node_id": node_id,
                            "evidence": list(evidence),
                        },
                    )
                except Exception as exc:
                    _logger.warning(
                        "could not checkpoint verified work milestone %s/%s: %s",
                        task.id,
                        node_id,
                        exc,
                    )
                    return
                checkpoint_id = (
                    str(checkpoint.get("checkpoint_id") or checkpoint.get("id") or "").strip()
                    or None
                )
                if checkpoint_id is None:
                    _logger.warning("checkpoint manager returned no checkpoint id for %s", task.id)
                    return
        # Typed evidence references (audit item 8): "service:..." evidence
        # strings are converted into resolved verification receipts so the
        # graph can prove why a milestone became VERIFIED.
        from athena.tasks.work_graph import EvidenceRef

        # Resolver-backed graphs must cite the actual service-issued
        # checkpoint manifest, not the diagnostic evidence label. The
        # manifest id is the receipt identity; the workspace fingerprint is
        # its immutable digest and the checkpoint timestamp is its revision.
        if checkpoint_id:
            evidence_refs: tuple[EvidenceRef, ...] = (
                EvidenceRef(
                    source_kind="verification_receipt",
                    source_id=str(checkpoint_id),
                    task_id=task.id,
                    digest=str(
                        (checkpoint or {}).get("manifest_digest")
                        or (checkpoint or {}).get("workspace_fingerprint")
                        or ""
                    )
                    or None,
                    revision=str((checkpoint or {}).get("timestamp") or "") or None,
                    verification_status="VERIFIED",
                ),
            )
        else:
            evidence_refs = tuple(
                EvidenceRef(
                    source_kind="verification_receipt",
                    source_id=str(item),
                    task_id=task.id,
                    verification_status="VERIFIED",
                )
                for item in evidence
            )
        try:
            graph.update(
                node_id,
                status=status,
                evidence=evidence,
                diagnosis=(str(observation["diagnosis"]) if observation.get("diagnosis") else None),
                checkpoint_id=checkpoint_id,
                evidence_refs=evidence_refs if status == "VERIFIED" else (),
            )
        except (KeyError, TypeError, ValueError) as exc:
            _logger.warning("invalid work graph observation ignored: %s", exc)
            return
        await self._task_store.update_metadata(
            task.id,
            {"_task_work_graph": graph.to_record()},
        )
        await self._emit(
            "WorkGraphUpdated",
            {
                "graph": graph.to_record(),
                "digest": graph.digest(),
                "node_id": node_id,
                "status": status,
            },
            task,
        )

    async def _verify_work_graph_on_complete(self, task, state, status) -> None:
        """Close the graph after canonical objective proof.

        A long task's milestone labels are planning obligations, not separate
        user-visible acceptance criteria. Once the kernel/reality boundary has
        proved the whole objective, the graph can close the already-activated
        chain and then advance the dependent ready chain using that same
        objective-level proof. Each milestone still gets its own durable
        checkpoint and evidence event; no capability result alone reaches here.
        """
        graph = state.work_graph
        if graph is None or status is not TaskStatus.COMPLETE:
            return
        # Close the current active node first, then walk the dependency graph.
        while True:
            active = next(
                (
                    node
                    for node in graph.nodes.values()
                    if node.kind == "milestone" and node.status == "IN_PROGRESS"
                ),
                None,
            )
            if active is not None:
                await self._record_work_graph_observation(
                    task,
                    state,
                    CapabilityResultBlock(
                        call_id=f"termination:work-graph:{active.node_id}",
                        capability_id="termination",
                        ok=True,
                        metadata={
                            "work_graph": {
                                "node_id": active.node_id,
                                "status": "VERIFIED",
                                "evidence": ["service:termination:objective-complete"],
                            }
                        },
                    ),
                )
                if graph.nodes[active.node_id].status == "IN_PROGRESS":
                    _logger.warning(
                        "work graph milestone %s remained in progress after completion proof; "
                        "checkpoint or observation boundary rejected the transition",
                        active.node_id,
                    )
                    return
                continue
            ready = graph.ready_nodes()
            if not ready:
                break
            node = ready[0]
            await self._activate_work_graph_node(
                task,
                state,
                node.node_id,
                evidence=(
                    f"kernel-completion-chain:{node.node_id}",
                    f"dependencies:{','.join(node.dependencies)}",
                ),
            )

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
def _input_tokens_of(
    response: ModelResponse,
    request: ModelRequest,
    *,
    estimator: ModelTokenEstimator | None = None,
) -> int:
    """Return reported input tokens or a conservative fallback ledger value."""
    try:
        usage = response.usage
    except AttributeError:
        usage = None
    count = int(getattr(usage, "input_tokens", None) or 0)
    if count > 0:
        return count
    estimate = _estimate_input_tokens(request, estimator=estimator)
    return estimate if estimate is not None else _display_input_estimate(request)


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


def _estimate_input_tokens(
    request: ModelRequest,
    *,
    estimator: ModelTokenEstimator | None = None,
) -> int | None:
    """Return the hard-admission bound for the complete request envelope."""
    return (estimator or ModelTokenEstimator()).upper_bound(request)


def _display_input_estimate(request: ModelRequest) -> int:
    """Cheap fallback for usage display when a profile declares no bound."""
    text = (
        (request.system or "")
        + "\n"
        + "\n".join(
            (
                message.conversation_text()
                if callable(getattr(message, "conversation_text", None))
                else message.text()
            )
            or ""
            for message in request.messages
        )
    )
    return max(1, (len(text) + 3) // 4)


def _output_tokens_of(response: ModelResponse) -> int:
    """Return real output-token count when reported; else a chars/4 estimate.

    Never approximates token count by block count (§19).
    """
    try:
        usage = response.usage
    except AttributeError:
        usage = None
    count = int(getattr(usage, "output_tokens", None) or 0)
    if count > 0:
        return count
    return sum(len(getattr(b, "text", None) or "") for b in response.blocks) // 4


def _actual_model_cost(
    info,
    response: ModelResponse,
    request: ModelRequest,
    *,
    estimator: ModelTokenEstimator | None = None,
) -> Decimal | None:
    """Prefer provider cost, then declared model pricing, else unknown."""
    usage = getattr(response, "usage", None)
    reported = getattr(usage, "cost_usd", None)
    if reported is not None:
        try:
            return Decimal(str(reported))
        except (TypeError, ValueError):
            pass
    pricing = getattr(info, "cost", None)
    if pricing is None:
        return None
    # A zero-token response legitimately costs zero when pricing is known.
    input_tokens = int(getattr(usage, "input_tokens", 0) or 0) or _estimate_input_tokens(
        request, estimator=estimator
    )
    output_tokens = int(getattr(usage, "output_tokens", 0) or 0) or _output_tokens_of(response)
    if input_tokens is None:
        return None
    cache_read = int(getattr(usage, "cache_read_tokens", 0) or 0)
    cache_write = int(getattr(usage, "cache_write_tokens", 0) or 0)
    uncached = getattr(usage, "uncached_input_tokens", None)
    if uncached is None:
        uncached = max(input_tokens - cache_read - cache_write, 0)
    else:
        uncached = max(int(uncached), 0)
    if pricing.per_1m_input is None and uncached:
        return None
    if cache_read and pricing.per_1m_cache_read_input is None:
        return None
    if cache_write and pricing.per_1m_cache_write_input is None:
        return None
    if pricing.per_1m_output is None and output_tokens:
        return None
    return (
        Decimal(str(pricing.per_1m_input or 0)) * uncached
        + Decimal(str(pricing.per_1m_cache_read_input or 0)) * cache_read
        + Decimal(str(pricing.per_1m_cache_write_input or 0)) * cache_write
        + Decimal(str(pricing.per_1m_output or 0)) * output_tokens
    ) / Decimal(1_000_000)


def _worst_case_cost(
    info,
    request: ModelRequest,
    *,
    estimator: ModelTokenEstimator | None = None,
) -> Decimal | None:
    """Estimate the bounded maximum cost from the actual compiled request."""
    input_tokens = _estimate_input_tokens(request, estimator=estimator)
    output_tokens = request.max_tokens or getattr(info, "max_output_tokens", None) or 4096
    pricing = getattr(info, "cost", None)
    if pricing is None or input_tokens is None:
        return None
    if pricing.per_1m_input is None or pricing.per_1m_output is None:
        return None
    cache_mode = str((request.metadata or {}).get("cache_mode") or "none").strip().lower()
    input_rates = [Decimal(str(pricing.per_1m_input))]
    if cache_mode not in {"", "none", "off"}:
        if pricing.per_1m_cache_read_input is None or pricing.per_1m_cache_write_input is None:
            return None
        input_rates.extend(
            [
                Decimal(str(pricing.per_1m_cache_read_input)),
                Decimal(str(pricing.per_1m_cache_write_input)),
            ]
        )
    input_rate = max(input_rates)
    output_rate = Decimal(str(pricing.per_1m_output))
    return (input_rate * input_tokens + output_rate * output_tokens) / Decimal(1_000_000)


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
