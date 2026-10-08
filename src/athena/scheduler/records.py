"""Durable schedule-record types and decoding.

Extracted from :mod:`athena.scheduler.scheduler` at a real ownership boundary:
record shapes, trigger codec, and job→spec rehydration are a persistence/codec
concern, not scheduler-loop mechanics.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

from athena.protocol.task_codec import decode_budget, decode_model_policy
from athena.protocol.ids import new_id
from athena.protocol.scheduling import TriggerSpec, TriggerType
from athena.protocol.tasks import (
    CapabilityPolicy,
    Criterion,
    DeliverySpec,
    ModelPolicy,
    MutationMode,
    NetworkPolicy,
    ResourceBudget,
    TaskExecutionPlan,
    TaskSpec,
    VerificationSpec,
    WorkspaceSpec,
    VerificationType,
)


@dataclass(frozen=True)
class TaskTemplate:
    objective: str
    # ``session_id`` remains a legacy input for hand-authored templates. A
    # schedule-owned continuity session is persisted separately so changing
    # the mode to ``fresh`` never accidentally reuses it.
    session_id: str | None = None
    continuity_session_id: str | None = None
    parent_task_id: str | None = None
    workspace_id: str | None = None
    workspace_root: str | None = None
    network_policy: str | None = None
    mutation_mode: str | None = None
    capability_allow: tuple[str, ...] = ()
    model_role: str = "primary"
    max_agent_iterations: int | None = None
    deadline: datetime | None = None
    delivery_channel: str | None = None
    delivery: DeliverySpec | None = None
    continuity: str = "fresh"
    acceptance_criteria: tuple[Criterion, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    capability_policy: CapabilityPolicy | None = None
    model_policy: ModelPolicy | None = None
    resource_budget: ResourceBudget | None = None
    autonomy: str = "supervised"
    # Service-owned, immutable-at-intake authority snapshot. The public
    # template remains descriptive; future occurrences read this separately
    # persisted snapshot so a model cannot widen its own schedule.
    authority_snapshot: Mapping[str, Any] = field(default_factory=dict)

    def build_task_spec(self, job_id: str, occurrence_key: str | None = None) -> TaskSpec:
        workspace = None
        authority_workspace = self.authority_snapshot.get("workspace")
        if not isinstance(authority_workspace, Mapping):
            authority_workspace = {}
        workspace_id = authority_workspace.get("id") or self.workspace_id
        workspace_root = authority_workspace.get("root") or self.workspace_root
        if workspace_id or workspace_root:
            workspace_kwargs: dict[str, Any] = {}
            network = authority_workspace.get("network_policy") or self.network_policy
            mutation = authority_workspace.get("mutation_mode") or self.mutation_mode
            if network:
                workspace_kwargs["network_policy"] = NetworkPolicy(str(network))
            if mutation:
                workspace_kwargs["mutation_mode"] = MutationMode(str(mutation))
            workspace = WorkspaceSpec(
                id=str(workspace_id or job_id),
                root=str(workspace_root or "."),
                readable=_path_rules(authority_workspace.get("readable")),
                writable=_path_rules(authority_workspace.get("writable")),
                temp_root=authority_workspace.get("temp_root"),
                execution_backend=authority_workspace.get("execution_backend"),
                revision=authority_workspace.get("revision"),
                **workspace_kwargs,
            )
        budget = _budget_from_record(self.authority_snapshot.get("resource_budget"))
        if budget is None:
            budget = self.resource_budget or ResourceBudget()
        if (
            self.max_agent_iterations is not None
            and self.resource_budget is None
            and not self.authority_snapshot.get("resource_budget")
        ):
            budget = ResourceBudget(max_agent_iterations=self.max_agent_iterations)
        capability_policy = (
            _capability_policy_from_record(self.authority_snapshot.get("capability_policy"))
            or self.capability_policy
        )
        if capability_policy is None:
            capability_policy = CapabilityPolicy(allow=self.capability_allow)
        model_policy = (
            _model_policy_from_record(self.authority_snapshot.get("model_policy"))
            or self.model_policy
        )
        if model_policy is None:
            model_policy = ModelPolicy(role=self.model_role)
        if (
            not self.authority_snapshot
            and self.capability_policy is None
            and not self.capability_allow
        ):
            # A hand-authored legacy template has no creator authority to
            # inherit. Keep it capability-free until a service-owned schedule
            # snapshot is supplied.
            capability_policy = CapabilityPolicy(deny=("*",))
        metadata = dict(self.metadata)
        lineage = dict(metadata.get("_schedule_lineage") or {})
        lineage["continuity"] = self.continuity
        if self.authority_snapshot.get("principal") and "principal_id" not in lineage:
            lineage["principal_id"] = self.authority_snapshot["principal"].get("principal_id")
        metadata["_schedule_lineage"] = lineage
        if occurrence_key is not None:
            metadata["_occurrence"] = occurrence_key
        metadata.setdefault(
            "autonomy", str(self.authority_snapshot.get("autonomy") or self.autonomy)
        )
        if self.authority_snapshot:
            metadata["_authority_snapshot"] = dict(self.authority_snapshot)
        # Scheduled occurrences consume the schedule's service-derived
        # execution plan, not current classification rules. Re-derive only
        # when a legacy job snapshot predates this field.
        execution_plan_record = self.authority_snapshot.get("execution_plan")
        execution_plan: TaskExecutionPlan | None = None
        if isinstance(execution_plan_record, Mapping):
            execution_plan = TaskExecutionPlan.from_record(execution_plan_record)
            metadata["_athena_work_class"] = execution_plan.work_class.value
            metadata["_athena_speculation_depth"] = execution_plan.speculation_depth.value
        # Fresh/previous-result/job-memory occurrences always mint a new
        # execution session. Only the explicit ``session`` continuity mode may
        # use the schedule-owned stable session. The fallback to session_id is
        # for old persisted templates and is never used for fresh mode.
        session_id = (
            self.continuity_session_id or self.session_id or new_id("session")
            if self.continuity == "session"
            else new_id("session")
        )
        scheduled_delivery = (
            _delivery_from_record(self.authority_snapshot.get("delivery"))
            if "delivery" in self.authority_snapshot
            else self.delivery
            or (None if not self.delivery_channel else DeliverySpec(channel=self.delivery_channel))
        )
        return TaskSpec(
            id=new_id("task"),
            objective=self.objective,
            acceptance_criteria=self.acceptance_criteria,
            session_id=session_id,
            parent_task_id=self.parent_task_id,
            workspace=workspace,
            capability_policy=capability_policy,
            model_policy=model_policy,
            resource_budget=budget,
            deadline=self.deadline,
            delivery=scheduled_delivery,
            metadata=metadata,
            execution_plan=execution_plan,
        )


@dataclass(frozen=True)
class ScheduledJob:
    id: str
    name: str
    trigger: TriggerSpec
    task_template: TaskTemplate
    timezone: str = "UTC"
    enabled: bool = True
    next_fire: datetime | None = None
    last_run: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)


def _to_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    try:
        return datetime.fromisoformat(str(value))
    except (TypeError, ValueError):
        return None


def _trigger_from_job(job: dict) -> TriggerSpec | None:
    meta = job.get("metadata")
    if isinstance(meta, dict) and meta.get("_trigger_spec"):
        return trigger_from_dict(meta["_trigger_spec"])
    payload = job.get("payload")
    if isinstance(payload, dict) and payload.get("trigger"):
        return trigger_from_dict(payload["trigger"])
    if isinstance(meta, dict) and meta.get("trigger"):
        return trigger_from_dict(meta["trigger"])
    return None


def _template_from_job(job: dict) -> TaskTemplate:
    payload = job.get("payload")
    meta = job.get("metadata")
    src = payload if isinstance(payload, dict) else (meta if isinstance(meta, dict) else {})
    raw_template = src.get("template")
    template = raw_template if isinstance(raw_template, dict) else src
    itinerary = template.get("task_template")
    active = itinerary if isinstance(itinerary, dict) else template
    authority = meta.get("_authority_snapshot") if isinstance(meta, dict) else None
    authority = dict(authority) if isinstance(authority, Mapping) else {}
    deadline = _to_dt(active.get("deadline"))
    return TaskTemplate(
        objective=active.get("objective") or job.get("name") or "",
        session_id=active.get("session_id"),
        continuity_session_id=active.get("continuity_session_id"),
        parent_task_id=active.get("parent_task_id"),
        workspace_id=active.get("workspace_id"),
        workspace_root=active.get("workspace_root"),
        network_policy=active.get("network_policy"),
        mutation_mode=active.get("mutation_mode"),
        capability_allow=tuple(active.get("capability_allow") or ()),
        model_role=active.get("model_role", "primary"),
        max_agent_iterations=active.get("max_agent_iterations"),
        deadline=deadline,
        delivery_channel=active.get("delivery_channel"),
        delivery=_delivery_from_record(active.get("delivery")),
        continuity=str(active.get("continuity") or "fresh"),
        acceptance_criteria=_criteria_from_records(active.get("acceptance_criteria")),
        metadata=dict(active.get("metadata") or {}),
        authority_snapshot=authority,
    )


def _path_rules(raw: Any) -> tuple:
    from athena.protocol.tasks import PathRule

    if not isinstance(raw, (list, tuple)):
        return ()
    return tuple(
        PathRule(path=str(item.get("path") or ""), allow=bool(item.get("allow", True)))
        for item in raw
        if isinstance(item, Mapping) and item.get("path")
    )


def _delivery_from_record(raw: Any) -> DeliverySpec | None:
    if not isinstance(raw, Mapping) or not raw.get("channel"):
        return None
    return DeliverySpec(
        channel=str(raw["channel"]),
        destination=(str(raw["destination"]) if raw.get("destination") is not None else None),
    )


def _capability_policy_from_record(raw: Any) -> CapabilityPolicy | None:
    if not isinstance(raw, Mapping):
        return None
    return CapabilityPolicy(
        effects=frozenset(str(value) for value in raw.get("effects") or ()),
        allow=tuple(str(value) for value in raw.get("allow") or ()),
        ask=tuple(str(value) for value in raw.get("ask") or ()),
        deny=tuple(str(value) for value in raw.get("deny") or ()),
    )


def _model_policy_from_record(raw: Any) -> ModelPolicy | None:
    if not isinstance(raw, Mapping):
        return None
    return decode_model_policy(raw)


def _budget_from_record(raw: Any) -> ResourceBudget | None:
    if not isinstance(raw, Mapping):
        return None
    return decode_budget(raw)


def _criteria_from_records(value: Any) -> tuple[Criterion, ...]:
    if not isinstance(value, (list, tuple)):
        return ()
    criteria: list[Criterion] = []
    for item in value:
        if not isinstance(item, Mapping):
            continue
        raw = item.get("verification")
        verification = None
        if isinstance(raw, Mapping):
            try:
                verification = VerificationSpec(
                    type=VerificationType(str(raw.get("type") or "manual")),
                    command=raw.get("command"),
                    path=raw.get("path"),
                    predicate=raw.get("predicate"),
                    capability=raw.get("capability"),
                )
            except ValueError:
                continue
        criteria.append(
            Criterion(
                id=str(item.get("id") or ""),
                description=str(item.get("description") or ""),
                verification=verification,
                required=bool(item.get("required", True)),
                evidence_required=bool(item.get("evidence_required", False)),
                evidence_requirement_id=(
                    str(item["evidence_requirement_id"])
                    if item.get("evidence_requirement_id") is not None
                    else None
                ),
            )
        )
    return tuple(criteria)


def trigger_to_spec(trigger: TriggerSpec) -> dict[str, Any]:
    return {
        "type": trigger.type.value,
        "at": trigger.at.isoformat() if trigger.at else None,
        "interval_seconds": trigger.interval_seconds,
        "cron": trigger.cron,
        "event_name": trigger.event_name,
        "event_filters": dict(trigger.event_filters),
        "timezone": trigger.timezone,
        "end_at": trigger.end_at.isoformat() if trigger.end_at else None,
        "times": trigger.times,
        "metadata": dict(trigger.metadata),
    }


def trigger_from_dict(data: Mapping[str, Any]) -> TriggerSpec:
    at = _to_dt(data.get("at"))
    end_at = _to_dt(data.get("end_at"))
    return TriggerSpec(
        type=TriggerType(data.get("type") or "interval"),
        at=at,
        interval_seconds=data.get("interval_seconds"),
        cron=data.get("cron"),
        event_name=data.get("event_name"),
        event_filters=dict(data.get("event_filters") or {}),
        timezone=data.get("timezone"),
        end_at=end_at,
        times=data.get("times"),
        metadata=dict(data.get("metadata") or {}),
    )
