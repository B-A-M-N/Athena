"""Canonical AgentRequest-to-TaskSpec admission assembly."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from athena.protocol.ids import new_id
from athena.service.spec_normalization import normalize_prebuilt_spec
from athena.service.capability_policy_intake import normalize_requested_capabilities
from athena.service.isolation_floor import resolve_isolation_floor
from athena.service.mutation_mode_reconciliation import resolve_mutation_mode
from athena.service.self_host_intake import apply_self_host_constraints
from athena.protocol.tasks import (
    AgentRequest,
    AutonomyLevel,
    MutationMode,
    NetworkPolicy,
    ResourceBudget,
    SpeculationDepth as ProtocolSpeculationDepth,
    TaskSpec,
    VerificationStrength,
    WorkClass as ProtocolWorkClass,
)
from athena.execution.environment import VerificationEnvironment
from athena.service.work_classification import SpeculationDepth, WorkClass
from athena.protocol.task_codec import decode_criteria
from athena.protocol.evidence import WorkIntent
from athena.service.continuation_resolution import (
    predecessor_obligation,
    resolve_continuation_intent,
)
from athena.service.plan_intake import build_admission_plan
from athena.service.records import default_model_policy
from athena.strategy import resolve_turn_intent
from athena.service.task_context_refs import context_refs_from_attachments
from athena.service.task_intake_ports import TaskIntakePorts

# ModelRouter LOCAL-only privacy gate (network-DENY narrowing).
OFFLINE_MODEL_PRIVACY = frozenset({"offline", "local"})


__all__ = ["TaskIntake", "TaskIntakePorts"]






def _work_intent_for(objective: str, *, prior_intent: WorkIntent | None = None) -> WorkIntent:
    """Map a turn's advisory intent onto the typed completion intent.

    The lexical classifier returns richer labels than the protocol enum has
    members for -- notably ``continuation``, which is a *referential* turn
    ("continue", "go ahead", "then commit it").  Such a turn cannot be typed
    as a response: it carries no answer of its own and its completion depends
    on real work evidence inherited from the referenced task.

    When a prior work intent is supplied (from the referenced task/turn),
    a continuation resolves to that intent -- never to a weaker OBSERVATION.

    Unknown or unmapped labels still fail closed to ``OBSERVATION``: an
    unrecognised action-shaped turn must not be satisfiable by a response
    alone.
    """
    kind = resolve_turn_intent(objective).kind
    try:
        return WorkIntent(kind)
    except ValueError:
        if prior_intent is not None:
            return prior_intent
        return WorkIntent.OBSERVATION


class TaskIntake:
    """Build the canonical TaskSpec at service admission.

    This is a mechanism only: policy and service invariants remain owned by
    AthenaService; TaskIntake receives the configured service and returns one
    immutable TaskSpec.
    """

    @staticmethod
    def normalize_spec(spec: TaskSpec, *, trusted: bool = False) -> TaskSpec:
        """Apply service-owned work classification to an already-built spec."""
        return normalize_prebuilt_spec(spec, trusted=trusted)

    @staticmethod
    def _apply_admission_negation_targets(workspace: Any, objective: str) -> Any:
        """Turn scoped admission negation into structural write denials.

        A clause like ``do not edit README`` authorizes mutation elsewhere but
        forbids README. Classification alone is insufficient; the deny rule is
        attached to the workspace contract so every write path, including
        speculative commit, crosses the same policy boundary.
        """
        from athena.protocol.admission_intent import resolve_admission_intent
        from athena.protocol.tasks import PathRule

        admission = resolve_admission_intent(objective)
        if workspace is None or not admission.negation_targets:
            return workspace
        denied = tuple(PathRule(path=target, allow=False) for target in sorted(admission.negation_targets))
        return replace(workspace, writable=workspace.writable + denied)

    def __init__(self, service: Any, *, ports: TaskIntakePorts | None = None) -> None:
        self._ports = ports or TaskIntakePorts(service)

    async def build_spec(
        self,
        request: AgentRequest,
        session_id: str,
        *,
        trusted_verification: VerificationEnvironment | None = None,
        trusted_self_host: bool = False,
        trusted_gate_criteria: tuple[str, ...] = (),
        trusted_gate_bundle: Mapping[str, Any] | None = None,
        trusted_mission_plan: Mapping[str, Any] | None = None,
    ) -> TaskSpec:
        ws = request.workspace or self._ports.default_workspace
        # Omitted autonomy is genuinely omitted: only the service resolves
        # its configured default. Interfaces do not manufacture their own
        # transport-local autonomy defaults.
        autonomy = request.autonomy or self._ports.config.autonomy_level
        self._ports.validate_request_metadata(request.metadata)
        # Preserve request metadata (autonomy + any caller-supplied fields)
        meta: dict[str, Any] = {"autonomy": autonomy.value}
        if request.metadata:
            meta.update(request.metadata)
        self_host = trusted_self_host
        if self_host:
            ws = apply_self_host_constraints(
                meta=meta,
                workspace=ws,
                trusted_verification=trusted_verification,
                trusted_gate_criteria=trusted_gate_criteria,
                trusted_gate_bundle=trusted_gate_bundle,
                trusted_mission_plan=trusted_mission_plan,
            )
        legacy_mutation_mode = meta.pop("mutation_mode", None)
        raw_mutation_mode = resolve_mutation_mode(request.mutation_mode, legacy_mutation_mode)
        work_class = WorkClass.of(request.prompt)
        # OFFLINE autonomy is a hard egress boundary (P0): the task's model
        # routing is narrowed to local-only models, not merely biased toward
        # them. Model calls do not pass through PolicyEngine; ModelRouter's
        # privacy gate is the authority that owns this boundary, and it only
        # enforces what the task's ModelPolicy carries. A network-DENY
        # workspace pins model egress the same way.
        model_policy = request.model_policy or default_model_policy()
        if autonomy is AutonomyLevel.OFFLINE or (
            ws.network_policy is not None
            and ws.network_policy == NetworkPolicy.DENY
            and model_policy.privacy not in OFFLINE_MODEL_PRIVACY
        ):
            if model_policy.privacy not in OFFLINE_MODEL_PRIVACY:
                model_policy = replace(model_policy, privacy="offline")
                meta["_athena_offline_narrowed"] = True
        ws = resolve_isolation_floor(
            ws,
            autonomy=autonomy,
            raw_mutation_mode=raw_mutation_mode,
            self_host=self_host,
            work_class=work_class,
        )
        protocol_work_class = ProtocolWorkClass(work_class.value)
        protocol_depth = (
            ProtocolSpeculationDepth.SINGLE_CANDIDATE
            if work_class is WorkClass.COMPLEX_CODING
            else ProtocolSpeculationDepth.NONE
        )
        verification_floor = (
            VerificationStrength.STRONG
            if work_class is WorkClass.COMPLEX_CODING
            else VerificationStrength.NONE
        )
        # Typed acceptance criteria are authoritative over legacy metadata.
        raw_criteria = meta.pop("acceptance_criteria", None)
        legacy_criteria = decode_criteria(raw_criteria) if raw_criteria is not None else ()
        if self_host:
            criteria = legacy_criteria
        else:
            criteria = self._ports.normalize_acceptance(request)
        # Normalize requested_capabilities into the capability policy.
        cap_policy = normalize_requested_capabilities(
            request.requested_capabilities,
            request.capability_policy,
        )
        continuation_intent = None
        continuation_obligation = None
        try:
            task_manager = self._ports.task_manager
            prior = (
                await task_manager.list_by_session(session_id)
                if task_manager is not None
                else []
            )
            continuation_intent = resolve_continuation_intent(request.prompt, prior)
            if continuation_intent is not None:
                predecessor = next(
                    (t for t in reversed(prior) if getattr(t, "work_intent", None) == continuation_intent),
                    None,
                )
                if predecessor is not None:
                    continuation_obligation = predecessor_obligation(predecessor)
        except Exception:
            continuation_intent = None
            continuation_obligation = None
        work_intent = request.work_intent or _work_intent_for(
            request.prompt, prior_intent=continuation_intent
        )
        ws = self._apply_admission_negation_targets(ws, request.prompt)
        execution_plan = build_admission_plan(
            work_class=work_class,
            acceptance_criteria=criteria,
            work_intent=work_intent,
            isolation_floor=ws.mutation_mode if ws is not None else MutationMode.DIRECT,
            verification_floor=verification_floor,
            predecessor_obligation=continuation_obligation,
            protocol_work_class=protocol_work_class,
            protocol_depth=protocol_depth,
        )
        if work_class is not WorkClass.NON_CODING:
            meta["_athena_work_class"] = work_class.value
            meta["_athena_speculation_depth"] = (
                SpeculationDepth.SINGLE_CANDIDATE.value
                if work_class is WorkClass.COMPLEX_CODING
                else SpeculationDepth.NONE.value
            )
        # Persist attachments as context refs.
        context_refs = context_refs_from_attachments(request.attachments)
        spec_kwargs: dict = dict(
            id=request.task_id or new_id("task"),
            objective=request.prompt,
            session_id=session_id,
            workspace=ws,
            model_policy=model_policy,
            resource_budget=request.resource_budget or ResourceBudget(),
            deadline=request.deadline,
            context_refs=tuple(context_refs),
            metadata=meta,
            execution_plan=execution_plan,
            work_intent=work_intent,
        )
        if criteria:
            spec_kwargs["acceptance_criteria"] = tuple(criteria)
        if cap_policy is not None:
            spec_kwargs["capability_policy"] = cap_policy
        return TaskSpec(**spec_kwargs)
