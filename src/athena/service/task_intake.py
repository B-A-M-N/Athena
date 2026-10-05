"""Canonical AgentRequest-to-TaskSpec admission assembly."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from athena.protocol.ids import new_id
from athena.service.evidence_obligation import (
    derive_evidence_obligation,
)
from athena.service.plan_reconciliation import merge_plans_monotonic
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
    TaskExecutionPlan,
    TaskSpec,
    VerificationStrength,
    WorkClass as ProtocolWorkClass,
)
from athena.execution.environment import VerificationEnvironment
from athena.service.work_classification import SpeculationDepth, WorkClass, decide_speculation
from athena.protocol.task_codec import decode_criteria
from athena.protocol.evidence import WorkIntent
from athena.service.records import default_model_policy
from athena.strategy import resolve_turn_intent
from athena.service.task_context_refs import context_refs_from_attachments
from athena.service.task_intake_ports import TaskIntakePorts

# ModelRouter LOCAL-only privacy gate (network-DENY narrowing).
OFFLINE_MODEL_PRIVACY = frozenset({"offline", "local"})


__all__ = ["TaskIntake", "TaskIntakePorts"]






def _work_intent_for(objective: str) -> WorkIntent:
    """Map a turn's advisory intent onto the typed completion intent.

    The lexical classifier returns richer labels than the protocol enum has
    members for -- notably ``continuation``, which is a *referential* turn
    ("continue", "go ahead", "then commit it").  Such a turn cannot be typed
    as a response: it carries no answer of its own and its completion depends
    on real work evidence.  It maps to ``OBSERVATION`` so termination still
    requires evidence rather than accepting prose.

    Unknown or unmapped labels fail closed to ``OBSERVATION`` for the same
    reason: an unrecognised action-shaped turn must not be satisfiable by a
    response alone.
    """
    kind = resolve_turn_intent(objective).kind
    try:
        return WorkIntent(kind)
    except ValueError:
        return WorkIntent.OBSERVATION


class TaskIntake:
    """Build the canonical TaskSpec at service admission.

    This is a mechanism only: policy and service invariants remain owned by
    AthenaService; TaskIntake receives the configured service and returns one
    immutable TaskSpec.
    """

    @staticmethod
    def normalize_spec(spec: TaskSpec, *, trusted: bool = False) -> TaskSpec:
        """Apply service-owned work classification to an already-built spec.

        Transports may construct provisional protocol objects, but they may
        not decide admission authority. Trusted internal records cannot remove
        a complex-coding decision or forge a stronger one.
        """
        decision = decide_speculation(spec.objective)
        metadata = dict(spec.metadata or {})
        workspace = spec.workspace
        work_intent = spec.work_intent or _work_intent_for(spec.objective)
        from athena.service.task_admission_floor import admitted_mutation_mode as _adm
        floor = _adm(decision.work_class, workspace.mutation_mode if workspace else None)
        current_plan = TaskExecutionPlan(
            work_class=ProtocolWorkClass(decision.work_class.value),
            speculation_depth=ProtocolSpeculationDepth(decision.depth.value),
            isolation_floor=floor,
            verification_floor=(
                VerificationStrength.STRONG
                if decision.work_class is WorkClass.COMPLEX_CODING
                else VerificationStrength.NONE
            ),
            work_intent=work_intent,
        )
        derived_floor = TaskExecutionPlan(
            work_class=ProtocolWorkClass(decision.work_class.value),
            speculation_depth=ProtocolSpeculationDepth(decision.depth.value),
            isolation_floor=floor,
            verification_floor=(
                VerificationStrength.STRONG
                if decision.work_class is WorkClass.COMPLEX_CODING
                else VerificationStrength.NONE
            ),
            evidence_obligation=derive_evidence_obligation(
                work_class=decision.work_class,
                acceptance_criteria=spec.acceptance_criteria,
                work_intent=work_intent,
            ),
        )
        # `derived_floor` already carries every field plus the evidence
        # obligation, so it is the derived plan directly; rebuilding a copy
        # of it would only risk the two drifting apart.
        current_plan = replace(derived_floor, work_intent=work_intent)
        if trusted and spec.execution_plan is not None:
            # A trusted internal schedule snapshot is admission authority, not
            # a caller suggestion.  Current safety rules may strengthen it,
            # but they may never silently downgrade a persisted decision.
            execution_plan = merge_plans_monotonic(spec.execution_plan, current_plan)
            metadata["_athena_work_class"] = execution_plan.work_class.value
            metadata["_athena_speculation_depth"] = execution_plan.speculation_depth.value
            if (
                execution_plan.work_class is ProtocolWorkClass.COMPLEX_CODING
                and workspace is not None
                and workspace.mutation_mode is MutationMode.DIRECT
            ):
                workspace = replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
            return replace(
                spec,
                workspace=workspace,
                metadata=metadata,
                execution_plan=execution_plan,
                work_intent=execution_plan.work_intent or work_intent,
            )
        # Trusted framework metadata may supply protected authority fields,
        # but it never bypasses deterministic safety floors. Apply the floors
        # before preserving any trusted, stricter metadata.
        metadata["_athena_work_class"] = decision.work_class.value
        metadata["_athena_speculation_depth"] = decision.depth.value
        if (
            decision.work_class is WorkClass.COMPLEX_CODING
            and workspace is not None
            and workspace.mutation_mode is MutationMode.DIRECT
        ):
            workspace = replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
        execution_plan = current_plan
        return replace(
            spec,
            workspace=workspace,
            metadata=metadata,
            execution_plan=execution_plan,
            work_intent=execution_plan.work_intent,
        )

    def __init__(self, service: Any, *, ports: TaskIntakePorts | None = None) -> None:
        self._ports = ports or TaskIntakePorts(service)

    def build_spec(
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
        work_intent = request.work_intent or _work_intent_for(request.prompt)
        execution_plan = TaskExecutionPlan(
            work_class=protocol_work_class,
            speculation_depth=protocol_depth,
            isolation_floor=ws.mutation_mode if ws is not None else MutationMode.DIRECT,
            verification_floor=verification_floor,
            evidence_obligation=derive_evidence_obligation(
                work_class=work_class,
                acceptance_criteria=criteria,
                work_intent=work_intent,
            ),
            work_intent=work_intent,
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
            work_intent=request.work_intent or _work_intent_for(request.prompt),
        )
        if criteria:
            spec_kwargs["acceptance_criteria"] = tuple(criteria)
        if cap_policy is not None:
            spec_kwargs["capability_policy"] = cap_policy
        return TaskSpec(**spec_kwargs)
