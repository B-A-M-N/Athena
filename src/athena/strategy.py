"""Deterministic affordance guidance for the single Athena model loop."""

from __future__ import annotations

from dataclasses import dataclass, field
from collections.abc import Iterable, Mapping
import hashlib
import json
from typing import Any

from athena.turn_intent import is_explicit_response_turn, resolve_turn_intent
from athena.route_profiles import (
    matches_identifier as _matches,
    route_kind_for,
    select_route_profile,
    tokens as _tokens,
)
from athena.protocol.context import (
    ActivationDecision,
    CapabilityNeed,
    CapabilityOpportunity,
    DiscoveryGap,
    StrategySelectionRecord,
)

# Re-exported vocabulary: these labels are shared with the turn-intent
# classifier and the route catalog, and are part of this module's public
# surface for existing importers.
from athena.strategy_constants import (
    ACT,
    CONTINUATION,
    DEFINITELY_RESPONSE_ONLY,
    DIRECT_EXECUTION,
    DISCOVER,
    EXECUTION,
    EXTERNAL_ACTION,
    GAP,
    MAY_REQUIRE_OBSERVATION_OR_ACTION,
    MISSING_AFFORDANCE,
    MUTATION,
    OBSERVABLE_WORK_REQUIRED,
    OBSERVATION,
    PERSISTENT_MUTATION,
    RESPOND,
    RESPONSE,
    RESPONSE_ONLY,
    SPECULATIVE_CHANGE,
)


# Workspace/observability vocabulary. A turn that *refers to* these is a
# question about observable state, not pure conversation — the model needs a
# tool surface to answer honestly even though the sentence is grammatically
# a question ("what changed in this repo?", "why is this test failing?").
# Strong terms almost always refer to the actual environment; weak terms
# count only inside a referential construction ("this test", "my config"),
# so instructional questions like "how do I create a Python file?" stay
# self-contained responses.
# Session-past referentials. Unlike live anaphora ("it", "that"), these
# name a point in the session's own history: what actually happened or was
# used is knowable only from observed session state, so a question frame
# carrying them requires evidence rather than prose recall.
# Referential continuation vocabulary. These turns only make sense against
# prior conversation or observed state ("yes, do that", "continue",
# "then commit it"), so they can never be classified response-only on
# surface grammar alone.
# Bare process continuations: single words that direct the agent to keep
# working. They are tool-eligible even though they name no object.


from athena.strategy_types import TurnIntent


# A hypothetical conditional ("what happens if…", "what would happen when…")
# asks about general behavior, not the current observable environment.
# Generic interrogatives ("who wrote Hamlet?", "when did X happen?") are
# general-knowledge questions, not references to observable environment.


@dataclass(frozen=True)
class StrategyAffordance:
    """Facts about one affordance visible to the advisory selector."""

    id: str
    description: str = ""
    available: bool = True
    scope: str = "system"
    dependency_ready: bool = True
    environment_compatible: bool = True
    proof: Mapping[str, Any] = field(default_factory=dict)
    effects: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    output_schema: Mapping[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "description": self.description,
            "available": self.available,
            "scope": self.scope,
            "dependency_ready": self.dependency_ready,
            "environment_compatible": self.environment_compatible,
            "proof": dict(self.proof),
            "effects": self.effects,
            "tags": self.tags,
            "output_schema": dict(self.output_schema),
        }


@dataclass(frozen=True)
class StrategyGuidance:
    """A small, model-visible hint—not a second planner or execution path."""

    route: str
    rationale: str
    candidates: tuple[str, ...] = ()
    missing_affordance: str | None = None
    gap_kind: str | None = None
    route_kind: str = "existing_primitive"
    affordances: tuple[StrategyAffordance, ...] = ()
    # These fields make the boundary explicit without giving strategy a
    # second planning loop. ``route`` remains a compatibility label for
    # existing callers; ``decision`` is the small behavioral contract used by
    # the kernel and model prompt.
    decision: str = RESPOND
    completion_mode: str = RESPONSE_ONLY
    discovery_state: str = "not_required"
    turn_intent: str = RESPONSE
    work_requirement: str = RESPONSE_ONLY
    capability_needs: tuple[CapabilityNeed, ...] = ()
    discovery_gaps: tuple[DiscoveryGap, ...] = ()
    activation_decisions: tuple[ActivationDecision, ...] = ()
    capability_opportunities: tuple[CapabilityOpportunity, ...] = ()

    def to_dict(self) -> dict[str, object]:
        return {
            "route": self.route,
            "rationale": self.rationale,
            "candidates": self.candidates,
            "missing_affordance": self.missing_affordance,
            "gap_kind": self.gap_kind,
            "route_kind": self.route_kind,
            "affordances": tuple(item.to_dict() for item in self.affordances),
            "decision": self.decision,
            "completion_mode": self.completion_mode,
            "discovery_state": self.discovery_state,
            "turn_intent": self.turn_intent,
            "work_requirement": self.work_requirement,
            "capability_needs": tuple(item.to_record() for item in self.capability_needs),
            "discovery_gaps": tuple(item.to_record() for item in self.discovery_gaps),
            "activation_decisions": tuple(item.to_record() for item in self.activation_decisions),
            "capability_opportunities": tuple(
                item.to_record() for item in self.capability_opportunities
            ),
        }


def select_strategy(
    objective: str,
    capability_ids: Iterable[str | Mapping[str, Any] | Any],
    *,
    discovery_state: str | None = None,
    missing_affordance: str | None = None,
    require_tools: bool = False,
    capability_needs: Iterable[CapabilityNeed | Mapping[str, Any]] = (),
    discovery_gaps: Iterable[DiscoveryGap | Mapping[str, Any]] = (),
) -> StrategyGuidance:
    """Select bounded advisory guidance from visible affordance evidence.

    The model still chooses the actual calls. This function only makes the
    existing architecture explicit and observable. Callers may provide legacy
    ids, descriptors, or fabric search records; all are normalized into the
    same typed evidence before selection.
    """
    text = str(objective or "").casefold()
    needs = tuple(_coerce_capability_need(value) for value in capability_needs)
    gaps = tuple(_coerce_discovery_gap(value) for value in discovery_gaps)
    missing_affordance = missing_affordance or next(
        (gap.required_capability for gap in gaps if gap.required_capability),
        None,
    )
    observed_needs = tuple(
        need
        for need in needs
        if need.kind
        in {
            "dependency_missing",
            "repeated_failure",
            "generated_capability_available",
            "skill_applicable",
            "untestable_requirement",
        }
    )
    intent = resolve_turn_intent(objective)
    # Only a DEFINITELY response-only turn has no capability surface at all.
    # This early return is important: discovery evidence is not harmless
    # presentation data, because exposing it changes model behavior and model
    # selection. But the advisory fine-grained ``kind`` is not the authority
    # here — the narrow channel is. A grammatical question referencing
    # workspace state ("what does this function do?") is response-kind in the
    # advisory metadata yet stays tool-eligible, so it falls through and is
    # answered from the visible affordance inventory.
    # ``require_tools`` remains the explicit caller exception for
    # providers/tests that insist on a tool-capable model even for a
    # definite response.
    if intent.channel == DEFINITELY_RESPONSE_ONLY and not require_tools:
        return StrategyGuidance(
            route=RESPOND,
            rationale=intent.rationale,
            decision=RESPOND,
            completion_mode=RESPONSE_ONLY,
            discovery_state="not_required",
            turn_intent=intent.kind,
            work_requirement=RESPONSE_ONLY,
        )
    affordances = tuple(_coerce_affordance(value) for value in capability_ids)
    available = {
        item.id
        for item in affordances
        if item.available and item.dependency_ready and item.environment_compatible
    }

    actionable = intent.requires_observable_work
    state = str(discovery_state or ("resolved" if affordances else "miss"))
    work_requirement = _work_requirement(objective, intent, missing_affordance)

    if missing_affordance and not any(item.id == missing_affordance for item in affordances):
        guidance = StrategyGuidance(
            route=GAP,
            rationale="Observed execution evidence established a required capability gap.",
            missing_affordance=missing_affordance,
            gap_kind="missing_affordance",
            route_kind="affordance_gap",
            affordances=affordances,
            decision=GAP,
            completion_mode=OBSERVABLE_WORK_REQUIRED,
            discovery_state=state,
            turn_intent=intent.kind,
            work_requirement=work_requirement,
        )
        return _with_observed_decisions(
            guidance,
            observed_needs,
            gaps,
            True,
        )

    # An empty inventory is not itself proof that the objective is
    # conversational. Keep response-only, discovery miss, and degraded
    # discovery distinct so an action task cannot be silently marked done.
    if not affordances:
        state = str(discovery_state or ("miss" if actionable else "not_required"))
        if actionable and state == "gap":
            return StrategyGuidance(
                route=GAP,
                rationale="Discovery established that the required affordance is unavailable.",
                missing_affordance=missing_affordance,
                gap_kind="missing_affordance",
                route_kind="affordance_gap",
                decision=GAP,
                completion_mode=OBSERVABLE_WORK_REQUIRED,
                discovery_state=state,
                turn_intent=intent.kind,
                work_requirement=work_requirement,
            )
        if actionable and state in {"miss", "degraded", "unavailable"}:
            rationale = (
                "Capability discovery is degraded; inspect the available action surface before proceeding."
                if state == "degraded"
                else "No suitable existing affordance was resolved; discover or reflect before claiming completion."
            )
            return StrategyGuidance(
                route=DISCOVER,
                rationale=rationale,
                gap_kind=f"discovery_{state}",
                route_kind="affordance_discovery",
                decision=DISCOVER,
                completion_mode=OBSERVABLE_WORK_REQUIRED,
                discovery_state=state,
                turn_intent=intent.kind,
                work_requirement=work_requirement,
            )
        return StrategyGuidance(
            route=RESPOND,
            rationale=(
                "No observable-work signal was detected; answer this conversational turn directly."
            ),
            gap_kind="empty_inventory" if state == "not_required" else f"discovery_{state}",
            decision=RESPOND,
            completion_mode=RESPONSE_ONLY,
            discovery_state=state,
            affordances=affordances,
            turn_intent=intent.kind,
            work_requirement=work_requirement,
            capability_needs=observed_needs,
            discovery_gaps=gaps,
            activation_decisions=_activation_decisions(
                affordances, observed_needs, gaps, actionable=actionable
            ),
        )

    if actionable and state in {"miss", "degraded", "unavailable"}:
        discovery_candidates = tuple(
            item.id for item in affordances if _matches(item.id, "capabilities")
        )
        detail = (
            "Capability discovery is degraded; use the bounded reflection surface before proceeding."
            if state == "degraded"
            else "The initial capability search missed this action; use reflection to discover a suitable affordance."
        )
        return StrategyGuidance(
            route=DISCOVER,
            rationale=detail,
            candidates=discovery_candidates,
            route_kind="affordance_discovery",
            affordances=affordances,
            decision=DISCOVER,
            completion_mode=OBSERVABLE_WORK_REQUIRED,
            discovery_state=state,
            turn_intent=intent.kind,
            work_requirement=work_requirement,
        )

    # Route is advisory evidence ranking over the visible descriptor
    # inventory, declared effects/tags, and readiness proof.  Profiles carry
    # no objective-keyword signals: a keyword must never summon a route or
    # manufacture a missing primitive (P1-24 removed the dead sets).
    selected_profile = select_route_profile(
        affordances,
        work_requirement=work_requirement,
        terms=frozenset(_tokens(text)),
        speculative_change=SPECULATIVE_CHANGE,
        observation=OBSERVATION,
    )
    preferred = tuple(selected_profile["preferred"])
    route = str(selected_profile["route"])
    rationale = str(selected_profile["rationale"])

    candidates = tuple(
        capability
        for capability in preferred
        if any(_matches(item_id, capability) for item_id in available)
    )
    if route == "direct" and not candidates:
        # A precise fabric match may be a valid primitive whose id is not in
        # the small compatibility preference list (for example ``schedule``).
        # Keep it visible as direct evidence instead of inventing a missing
        # ``capabilities`` umbrella gap.
        candidates = tuple(sorted(available))
    exact_observed = tuple(
        dict.fromkeys(
            need.required_capability
            for need in observed_needs
            if need.required_capability in available
        )
    )
    if exact_observed:
        candidates = (
            *exact_observed,
            *tuple(item for item in candidates if item not in exact_observed),
        )
    # The first candidate names the selected route's primary affordance.  A
    # convenient fallback must not make a materially different route look
    # equivalent to the requested one.
    preferred_record = (
        next((item for item in affordances if _matches(item.id, preferred[0])), None)
        if preferred
        else None
    )
    # Direct work can use any visible primitive in its ordered preference
    # list; the absence of the optional ``capabilities`` umbrella must not
    # turn an otherwise usable ``execute`` or ``fs`` primitive into a gap.
    primary_missing = not any(_matches(item_id, preferred[0]) for item_id in available)
    missing = (
        preferred[0]
        if preferred and primary_missing and (route != "direct" or not candidates)
        else None
    )
    if missing is not None:
        gap_kind = "missing_affordance"
        if preferred_record is not None and not preferred_record.dependency_ready:
            gap_kind = "dependency_unready"
        elif preferred_record is not None and not preferred_record.environment_compatible:
            gap_kind = "environment_incompatible"
        elif preferred_record is not None and not preferred_record.available:
            gap_kind = "unavailable"
        return StrategyGuidance(
            route="affordance_gap",
            rationale=f"Preferred route {missing!r} is not currently available; inspect or build a bounded replacement.",
            candidates=(),
            missing_affordance=missing,
            gap_kind=gap_kind,
            route_kind=route_kind_for(route),
            affordances=affordances,
            decision=GAP,
            completion_mode=OBSERVABLE_WORK_REQUIRED,
            discovery_state=str(discovery_state or "resolved"),
            turn_intent=intent.kind,
            work_requirement=work_requirement,
        )
    guidance = StrategyGuidance(
        route,
        rationale,
        candidates,
        route_kind=route_kind_for(route),
        affordances=affordances,
        decision=ACT if actionable else RESPOND,
        completion_mode=OBSERVABLE_WORK_REQUIRED if actionable else RESPONSE_ONLY,
        discovery_state=str(discovery_state or "resolved"),
        turn_intent=intent.kind,
        work_requirement=work_requirement,
    )
    guidance = _with_observed_decisions(guidance, observed_needs, gaps, actionable)
    return guidance


def build_strategy_selection_record(
    guidance: StrategyGuidance,
    *,
    task: Any,
    cost_per_validation: float = 0.25,
) -> StrategySelectionRecord:
    """Describe the advisory route choice against the current task boundary.

    This function records evidence only. ``select_strategy`` remains the
    deterministic advisory selector, AgentKernel remains the action authority,
    and a Fusion experiment still requires its own candidate verification and
    RealityCoordinator promotion.
    """
    workspace = getattr(task, "workspace", None)
    baseline = {
        "workspace_id": str(getattr(workspace, "id", "") or ""),
        "workspace_revision": str(getattr(workspace, "revision", "") or ""),
    }
    budget = getattr(task, "resource_budget", None)
    budget_record: dict[str, Any] = {}
    if budget is not None:
        to_record = getattr(budget, "to_record", None)
        budget_record = dict(to_record() if callable(to_record) else vars(budget))
        budget_record = {key: str(value) for key, value in budget_record.items()}
    criteria = tuple(
        f"{criterion.id}:{criterion.required}"
        for criterion in (getattr(task, "acceptance_criteria", ()) or ())
    )
    complexity = guidance.work_requirement in {SPECULATIVE_CHANGE, "complex_coding"}
    mutation = guidance.work_requirement in {PERSISTENT_MUTATION, SPECULATIVE_CHANGE}
    uncertainty = "high" if complexity else "medium" if mutation else "low"
    alternatives = ("sequential", "speculative") if mutation else ("sequential",)
    validation_cost = 1.0 if mutation else 0.0
    rollback = bool(mutation and workspace is not None)
    critical_path = "isolated_validation_before_critical_path" if mutation else "none"
    digest_payload = {
        "task_id": str(getattr(task, "id", "") or ""),
        "workspace_baseline": baseline,
        "acceptance_criteria": criteria,
        "selected_route": guidance.route,
        "work_requirement": guidance.work_requirement,
    }
    baseline_id = hashlib.sha256(
        json.dumps(digest_payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return StrategySelectionRecord(
        selected_route=guidance.route,
        selected_by="deterministic_advisory_strategy",
        uncertainty=uncertainty,
        viable_alternatives=alternatives,
        estimated_validation_cost=validation_cost * max(0.0, float(cost_per_validation)),
        available_budget=budget_record,
        rollback_feasible=rollback,
        critical_path_effect=critical_path,
        workspace_baseline={**baseline, "baseline_id": baseline_id},
        acceptance_criteria=criteria,
        evidence=(
            f"work_requirement:{guidance.work_requirement}",
            f"route:{guidance.route}",
            f"acceptance_count:{len(criteria)}",
            f"rollback_feasible:{rollback}",
        ),
    )


def _work_requirement(objective: str, intent: TurnIntent, missing_affordance: str | None) -> str:
    """Classify task need independently from the visible capability inventory."""
    if missing_affordance:
        # Preserve the observed operational need while still allowing an
        # already-visible exact primitive to be selected as the direct route.
        if intent.kind in {MUTATION, EXTERNAL_ACTION}:
            terms = set(_tokens(objective))
            if terms & {
                "bug",
                "class",
                "code",
                "function",
                "implementation",
                "logic",
                "module",
                "parser",
                "package",
                "repair",
                "test",
                "tests",
            }:
                return SPECULATIVE_CHANGE
        return MISSING_AFFORDANCE
    if intent.kind in {MUTATION, EXTERNAL_ACTION}:
        terms = set(_tokens(objective))
        complexity_terms = {
            "alternative",
            "architecture",
            "broad",
            "candidate",
            "complex",
            "experiment",
            "isolate",
            "migration",
            "migrate",
            "multiple",
            "refactor",
            "rewrite",
            "shadow",
            "speculative",
        }
        code_terms = {
            "bug",
            "class",
            "code",
            "function",
            "implementation",
            "logic",
            "module",
            "parser",
            "package",
            "test",
            "tests",
        }
        simple_document_terms = {
            "docs",
            "documentation",
            "readme",
            "spelling",
            "text",
            "typo",
            "word",
        }
        if terms & complexity_terms or (terms & code_terms and not terms & simple_document_terms):
            return SPECULATIVE_CHANGE
        return PERSISTENT_MUTATION
    if intent.requires_observable_work:
        return DIRECT_EXECUTION
    return RESPONSE_ONLY


def objective_requires_observable_work(objective: str) -> bool:
    """Compatibility wrapper around the frame-aware intent classifier."""
    return resolve_turn_intent(objective).requires_observable_work


def _coerce_affordance(value: str | Mapping[str, Any] | Any) -> StrategyAffordance:
    if isinstance(value, StrategyAffordance):
        return value
    if isinstance(value, str):
        return StrategyAffordance(id=value)
    if isinstance(value, Mapping):
        optimizer = value.get("optimizer")
        optimizer = optimizer if isinstance(optimizer, Mapping) else {}
        return StrategyAffordance(
            id=str(value.get("id") or ""),
            description=str(value.get("description") or ""),
            available=str(value.get("availability") or "available") == "available"
            and bool(value.get("available", True)),
            scope=str(value.get("scope") or "system"),
            dependency_ready=bool(
                value.get("dependency_ready", optimizer.get("dependency_available", True))
            ),
            environment_compatible=bool(
                value.get(
                    "environment_compatible",
                    optimizer.get("environment_compatible", True),
                )
            ),
            proof=dict(value.get("proof") or optimizer),
            effects=tuple(sorted(_string_values(value.get("effects")))),
            tags=tuple(sorted(_string_values(value.get("tags")))),
            output_schema=dict(value.get("output_schema") or {}),
        )
    identifier = str(getattr(value, "id", ""))
    availability = getattr(getattr(value, "availability", None), "value", "available")
    origin = getattr(getattr(value, "origin", None), "value", "system")
    return StrategyAffordance(
        id=identifier,
        description=str(getattr(value, "description", "") or ""),
        available=availability == "available",
        scope=origin,
        effects=tuple(sorted(_string_values(getattr(value, "effects", ())))),
        tags=tuple(sorted(_string_values(getattr(value, "tags", ())))),
        output_schema=dict(getattr(value, "output_schema", None) or {}),
    )


def _coerce_capability_need(value: CapabilityNeed | Mapping[str, Any]) -> CapabilityNeed:
    if isinstance(value, CapabilityNeed):
        return value
    return CapabilityNeed(
        need_id=str(value.get("need_id") or value.get("id") or "need"),
        kind=str(value.get("kind") or "observed_need"),
        description=str(value.get("description") or ""),
        required_capability=(
            str(value["required_capability"]) if value.get("required_capability") else None
        ),
        evidence=tuple(str(item) for item in (value.get("evidence") or ())),
    )


def _coerce_discovery_gap(value: DiscoveryGap | Mapping[str, Any]) -> DiscoveryGap:
    if isinstance(value, DiscoveryGap):
        return value
    return DiscoveryGap(
        gap_id=str(value.get("gap_id") or value.get("id") or "gap"),
        required_capability=str(
            value.get("required_capability") or value.get("missing_affordance") or ""
        ),
        reason=str(value.get("reason") or "observed discovery gap"),
        evidence=tuple(str(item) for item in (value.get("evidence") or ())),
        kind=str(value.get("kind") or "missing_affordance"),
    )


def _activation_decisions(
    affordances: tuple[StrategyAffordance, ...],
    needs: tuple[CapabilityNeed, ...],
    gaps: tuple[DiscoveryGap, ...],
    *,
    actionable: bool,
) -> tuple[ActivationDecision, ...]:
    records: list[ActivationDecision] = []
    for item in affordances:
        need = next(
            (
                value
                for value in needs
                if value.required_capability and _matches(item.id, value.required_capability)
            ),
            None,
        )
        gap = next(
            (
                value
                for value in gaps
                if value.required_capability and _matches(item.id, value.required_capability)
            ),
            None,
        )
        evidence = tuple(need.evidence if need else ()) + tuple(gap.evidence if gap else ())
        if not item.dependency_ready:
            disposition, reason = "unavailable", "dependency evidence is not ready"
        elif not item.environment_compatible:
            disposition, reason = "unavailable", "environment evidence is incompatible"
        elif not item.available:
            disposition, reason = "unavailable", "capability is not currently available"
        elif need is not None:
            disposition, reason = "considered", need.description or "matched observed need"
        elif gap is not None:
            disposition, reason = "considered", gap.reason
        else:
            disposition, reason = (
                ("skipped", "no observed requirement matched this capability")
                if actionable
                else ("deferred", "not needed for this response-only turn")
            )
        records.append(
            ActivationDecision(
                capability_id=item.id,
                disposition=disposition,
                reason=reason,
                evidence=evidence,
                need_id=need.need_id if need else None,
                gap_id=gap.gap_id if gap else None,
            )
        )
    existing = {record.capability_id for record in records}
    for gap in gaps:
        if gap.required_capability and gap.required_capability not in existing:
            records.append(
                ActivationDecision(
                    capability_id=gap.required_capability,
                    disposition="missing",
                    reason=gap.reason,
                    evidence=gap.evidence,
                    gap_id=gap.gap_id,
                )
            )
            existing.add(gap.required_capability)
    return tuple(records)


def _with_observed_decisions(
    guidance: StrategyGuidance,
    needs: tuple[CapabilityNeed, ...],
    gaps: tuple[DiscoveryGap, ...],
    actionable: bool,
) -> StrategyGuidance:
    decisions = _activation_decisions(
        guidance.affordances,
        needs,
        gaps,
        actionable=actionable,
    )
    opportunities = tuple(
        CapabilityOpportunity(
            capability_id=record.capability_id,
            source="observed_fact",
            reason=record.reason,
            evidence=record.evidence,
            need_id=record.need_id,
            gap_id=record.gap_id,
        )
        for record in decisions
        if record.disposition in {"considered", "missing", "unavailable"}
    )
    return StrategyGuidance(
        **{
            **guidance.__dict__,
            "capability_needs": needs,
            "discovery_gaps": gaps,
            "activation_decisions": decisions,
            "capability_opportunities": opportunities,
        }
    )


def _string_values(values: Any) -> set[str]:
    if isinstance(values, str):
        values = (values,)
    return {
        str(getattr(value, "value", value)).casefold()
        for value in (values or ())
        if str(getattr(value, "value", value)).strip()
    }


__all__ = [
    "ACT",
    "DISCOVER",
    "GAP",
    "OBSERVABLE_WORK_REQUIRED",
    "RESPOND",
    "RESPONSE",
    "OBSERVATION",
    "EXECUTION",
    "MUTATION",
    "EXTERNAL_ACTION",
    "CONTINUATION",
    "DEFINITELY_RESPONSE_ONLY",
    "MAY_REQUIRE_OBSERVATION_OR_ACTION",
    "RESPONSE_ONLY",
    "DIRECT_EXECUTION",
    "PERSISTENT_MUTATION",
    "SPECULATIVE_CHANGE",
    "MISSING_AFFORDANCE",
    "TurnIntent",
    "StrategyAffordance",
    "StrategyGuidance",
    "objective_requires_observable_work",
    "resolve_turn_intent",
    "is_explicit_response_turn",
    "select_strategy",
]
