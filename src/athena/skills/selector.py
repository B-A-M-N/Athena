"""Skill selection (BUILDSPEC 67 progressive disclosure, BHV-105).

Selects a bounded set of relevant skills for a given task objective by ranking
truth / description relevance. Ensures only the selected SKILL.md bodies (not
every installed skill) are injected. This is the raised-relevance step between
"all skill metadata" and "selected SKILL.md".
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Mapping
from typing import Any, Sequence

from athena.skills.models import Skill, SkillSelectionRecord

_TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,}")
_SKIPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "for",
        "in",
        "on",
        "at",
        "with",
        "using",
        "please",
        "help",
        "that",
        "this",
        "is",
        "are",
        "be",
    }
)


class SkillSelector:
    """Ranks skills by trigger/keyword overlap with the task objective."""

    def __init__(self, *, min_score: float = 0.0) -> None:
        self.min_score = min_score

    async def select(
        self,
        *,
        task_objective: str,
        available: Sequence[Skill],
        limit: int,
        task_context: Mapping[str, Any] | None = None,
    ) -> list[Skill]:
        _records, selected = await self.select_with_evidence(
            task_objective=task_objective,
            available=available,
            limit=limit,
            task_context=task_context,
        )
        return selected

    async def select_with_evidence(
        self,
        *,
        task_objective: str,
        available: Sequence[Skill],
        limit: int,
        task_context: Mapping[str, Any] | None = None,
    ) -> tuple[tuple[SkillSelectionRecord, ...], list[Skill]]:
        """Return selection decisions plus the selected skills.

        Every applicable skill is recorded as an opportunity, including skills
        below the limit.  The context compiler persists these decisions as
        evidence so later reuse can distinguish selection from application.
        """
        context = dict(task_context or {})
        context.setdefault("objective", task_objective)
        if not task_objective:
            return (), []
        objective_tokens = set(self._tokens(task_objective))
        objective_intents = classify_intents(task_objective)
        benchmark_only = context.get("_skill_benchmark") is True
        task_class = classify_task_class(task_objective)
        environment = environment_fingerprint(context)
        scored: list[tuple[float, Skill]] = []
        records: list[SkillSelectionRecord] = []
        for skill in available:
            applicable = self._applicable(skill, context)
            if not applicable:
                continue
            score = self._score(skill, objective_tokens, objective_intents)
            eligible = score >= self.min_score
            if eligible:
                scored.append((score, skill))
            records.append(
                SkillSelectionRecord(
                    skill_id=skill.id,
                    version=int(skill.version or 1),
                    task_class=task_class,
                    environment_fingerprint=environment,
                    score=score,
                    applicable=True,
                    selected=False,
                    reason=(
                        "deterministic applicability plus relevance score"
                        if eligible
                        else "applicable but below selection threshold"
                    ),
                    evidence=self._evidence(skill, objective_tokens, objective_intents, score),
                )
            )
        scored.sort(key=lambda t: t[0], reverse=True)
        if benchmark_only:
            relevant_threshold = float(context.get("benchmark_relevance_threshold") or 0.0)
            selected_skills = [skill for score, skill in scored if score >= relevant_threshold][
                :limit
            ]
            selected_skills = [
                skill
                for skill in selected_skills
                if not (set(self._incompatible_intents(skill)) & objective_intents)
            ]
        else:
            selected_skills = [skill for _score, skill in scored[:limit]]
        selected_ids = {(skill.id, int(skill.version or 1)) for skill in selected_skills}
        records = [
            record.__class__(
                **{
                    **record.__dict__,
                    "selected": (record.skill_id, record.version) in selected_ids,
                }
            )
            for record in records
        ]
        return tuple(records), selected_skills

    def _evidence(
        self,
        skill: Skill,
        objective_tokens: set[str],
        objective_intents: frozenset[str],
        score: float,
    ) -> tuple[str, ...]:
        trigger_hits = tuple(
            trigger
            for trigger in skill.triggers
            if self._trigger_score(trigger, objective_tokens) > 0
        )
        metadata = self._athena_metadata(skill).get("evidence") or {}
        evidence = [f"trigger_matches:{trigger}" for trigger in trigger_hits]
        if metadata.get("verified_reuses"):
            evidence.append(f"verified_reuses:{int(metadata['verified_reuses'])}")
        if metadata.get("failed_reuses"):
            evidence.append(f"failed_reuses:{int(metadata['failed_reuses'])}")
        intent_matches = self._intent_matches(skill, objective_intents)
        evidence.extend(f"intent_matches:{intent}" for intent in sorted(intent_matches))
        evidence.append(f"score:{score:.6f}")
        return tuple(evidence)

    def _score(
        self, skill: Skill, objective_tokens: set[str], objective_intents: frozenset[str]
    ) -> float:
        score = 0.0
        skill_tokens = set(self._tokens(skill.description))
        for trigger in skill.triggers:
            score += self._trigger_score(trigger, objective_tokens)
        overlap = len(skill_tokens & objective_tokens)
        if overlap:
            score += 1.0 * overlap
        evidence = self._athena_metadata(skill).get("evidence") or {}
        score += min(float(evidence.get("verified_reuses") or 0), 3.0) * 0.25
        # Proposal confidence is not reliability.  Exact observed failures
        # must reduce preference, otherwise a plausible but repeatedly harmful
        # skill remains selected forever.
        score -= min(float(evidence.get("failed_reuses") or 0), 4.0) * 0.75
        score += 2.0 if self._intent_matches(skill, objective_intents) else 0.0
        return score

    @classmethod
    def _applicability(cls, skill: Skill) -> Mapping[str, Any]:
        meta = cls._athena_metadata(skill)
        applicability = meta.get("applicability")
        return applicability if isinstance(applicability, Mapping) else {}

    @classmethod
    def _declared_intents(cls, skill: Skill) -> frozenset[str]:
        applicability = cls._applicability(skill)
        values = applicability.get("supported_intents") or cls._athena_metadata(skill).get(
            "supported_intents"
        )
        return frozenset(str(value).casefold() for value in (values or ()))

    @classmethod
    def _incompatible_intents(cls, skill: Skill) -> frozenset[str]:
        applicability = cls._applicability(skill)
        values = applicability.get("incompatible_intents") or cls._athena_metadata(skill).get(
            "incompatible_intents"
        )
        return frozenset(str(value).casefold() for value in (values or ()))

    @classmethod
    def _effective_intents(cls, skill: Skill) -> frozenset[str]:
        declared = cls._declared_intents(skill)
        if declared:
            return declared
        text = " ".join((skill.name, skill.description, *skill.triggers))
        return classify_intents(text)

    @classmethod
    def _intent_matches(cls, skill: Skill, objective_intents: frozenset[str]) -> frozenset[str]:
        return cls._effective_intents(skill) & objective_intents

    @staticmethod
    def _athena_metadata(skill: Skill) -> Mapping[str, Any]:
        raw = skill.metadata.get("athena") if isinstance(skill.metadata, Mapping) else None
        return raw if isinstance(raw, Mapping) else {}

    @classmethod
    def _applicable(cls, skill: Skill, context: Mapping[str, Any]) -> bool:
        """Apply explicit scope/prerequisite gates after keyword discovery."""
        meta = cls._athena_metadata(skill)
        if skill.scope == "project":
            project_id = context.get("project_id")
            owner = meta.get("project_id") or meta.get("owner")
            if not project_id:
                return False
            if owner and project_id and str(owner) != str(project_id):
                return False
            if owner and not project_id:
                return False
        owner = meta.get("user_id") or meta.get("principal_id")
        principal = context.get("principal_id")
        if owner and principal and str(owner) != str(principal):
            return False
        if owner and not principal:
            return False
        applicability = cls._applicability(skill)
        objective_intents = classify_intents(str(context.get("objective") or ""))
        if objective_intents & cls._incompatible_intents(skill):
            return False
        # ``supported_intents`` is a positive ranking signal, not a hard gate
        # (audit item 11): a skill with useful instructions still applies to a
        # task whose objective wording does not match a fixed intent label.
        # An explicit ``require_supported_intent: true`` opts into the gate.
        supported_intents = cls._declared_intents(skill)
        require_intent = bool(cls._applicability(skill).get("require_supported_intent"))
        if (
            cls._incompatible_intents(skill)
            and objective_intents
            and cls._incompatible_intents(skill) & objective_intents
        ):
            return False
        if require_intent and objective_intents and supported_intents:
            if not (objective_intents & supported_intents):
                return False
        required = applicability.get("required_capabilities") or meta.get("required_capabilities")
        available = set(str(value) for value in (context.get("available_capabilities") or ()))
        if required and not set(str(value) for value in required).issubset(available):
            return False

        # Generic applicability (audit item 11): resource classes, task
        # properties, and normalized tags are primary applicability signals;
        # built-in intent labels are optional ranking features only.
        required_resources = applicability.get("required_resource_classes")
        if required_resources:
            available_resources = set(
                str(value) for value in (context.get("resource_classes") or ())
            )
            if not set(str(value) for value in required_resources).issubset(available_resources):
                return False
        required_tags = applicability.get("required_tags")
        if required_tags:
            # ``required_tags`` describes environmental/task requirements:
            # compare against the task's contextual tags, not the skill's
            # own descriptive metadata (audit item 13).
            contextual_tags = set(str(value).casefold() for value in (context.get("tags") or ()))
            wanted = set(str(value).casefold() for value in required_tags)
            if not wanted.issubset(contextual_tags):
                return False
        task_properties = applicability.get("task_properties")
        if task_properties:
            actual_properties = context.get("task_properties")
            if not isinstance(actual_properties, Mapping):
                return False
            for key, expected in task_properties.items():
                if str(actual_properties.get(key)) != str(expected):
                    return False
        required_dependencies = applicability.get("required_dependencies") or meta.get(
            "required_dependencies"
        )
        dependencies = set(str(value) for value in (context.get("dependencies") or ()))
        if required_dependencies and not set(
            str(value) for value in required_dependencies
        ).issubset(dependencies):
            return False
        environment = applicability.get("environment")
        if environment:
            actual = context.get("environment")
            allowed = (
                {str(value) for value in environment}
                if isinstance(environment, (list, tuple, set))
                else {str(environment)}
            )
            if str(actual) not in allowed:
                return False
        failure_terms = set(
            cls._tokens(
                " ".join(str(value) for value in (meta.get("known_failure_conditions") or ()))
            )
        )
        objective_terms = set(cls._tokens(str(context.get("objective") or "")))
        if failure_terms & objective_terms:
            return False
        return not (
            set(cls._incompatible_intents(skill)) & objective_intents
            or context.get("incompatible_intents")
            and set(context.get("incompatible_intents") or ()) & objective_intents
        )

    @staticmethod
    def _trigger_score(trigger: str, objective_tokens: set[str]) -> float:
        trigger_l = trigger.lower().strip()
        if trigger_l in objective_tokens:
            return 3.0
        parts = set(SkillSelector._tokens(trigger_l))
        if not parts:
            return 0.0
        intersection = parts & objective_tokens
        return 1.5 * (len(intersection) / len(parts))

    @staticmethod
    def _tokens(text: str) -> list[str]:
        return [w.lower() for w in _TOKEN_RE.findall(text or "") if w.lower() not in _SKIPWORDS]


_INTENT_MARKERS = (
    (
        "deployment",
        frozenset(
            {
                "deploy",
                "deployment",
                "deploying",
                "rollout",
                "ship",
                "cluster",
                "kubernetes",
                "service",
            }
        ),
    ),
    (
        "release",
        frozenset({"release", "publish", "artifact", "package", "version", "build", "ship"}),
    ),
    (
        "debugging",
        frozenset({"debug", "bug", "fix", "repair", "error", "failing", "test", "broken"}),
    ),
    (
        "research",
        frozenset({"research", "investigate", "source", "evidence", "compare", "comparison"}),
    ),
    (
        "database",
        frozenset(
            {
                "database",
                "postgres",
                "relational",
                "store",
                "schema",
                "table",
                "migration",
                "upgrade",
            }
        ),
    ),
    (
        "maintenance",
        frozenset({"refactor", "maintain", "migrate", "cleanup", "document", "documentation"}),
    ),
)


def classify_intents(objective: str) -> frozenset[str]:
    """Classify a task into bounded intent labels without a model call."""
    tokens = set(SkillSelector._tokens(objective))
    return frozenset(intent for intent, markers in _INTENT_MARKERS if tokens.intersection(markers))


_TASK_CLASS_MARKERS = (
    ("deployment", ("deploy", "deployment", "rollout", "cluster", "kubernetes", "service")),
    ("release", ("release", "publish", "artifact", "package", "version")),
    ("debugging", ("debug", "bug", "fix", "repair", "error", "failing", "test")),
    ("research", ("research", "investigate", "source", "evidence", "compare")),
    ("maintenance", ("refactor", "maintain", "migrate", "cleanup", "document")),
)


def classify_task_class(objective: str) -> str:
    """Return a bounded, deterministic task class for reuse evidence."""
    tokens = set(SkillSelector._tokens(objective))
    for label, markers in _TASK_CLASS_MARKERS:
        if tokens.intersection(markers):
            return label
    return "general"


def environment_fingerprint(context: Mapping[str, Any]) -> str:
    """Hash non-secret operating conditions relevant to skill applicability."""
    workspace = context.get("workspace") or {}
    if not isinstance(workspace, Mapping):
        workspace = {"id": str(workspace)}
    inventory = context.get("effective_inventory")
    payload = {
        "project_id": str(context.get("project_id") or workspace.get("id") or ""),
        "environment": str(context.get("environment") or ""),
        "available_capabilities": sorted(
            str(value) for value in (context.get("available_capabilities") or ())
        ),
        "dependencies": sorted(str(value) for value in (context.get("dependencies") or ())),
        "resource_classes": sorted(str(value) for value in (context.get("resource_classes") or ())),
        "tags": sorted(str(value).casefold() for value in (context.get("tags") or ())),
        "task_properties": {
            str(key): str(value)
            for key, value in (
                context.get("task_properties") or {}
                if isinstance(context.get("task_properties"), Mapping)
                else {}
            ).items()
        },
        "inventory_fingerprint": str(
            inventory.to_record().get("fingerprint") if inventory is not None else ""
        ),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"env_{digest}"


__all__ = [
    "SkillSelector",
    "classify_intents",
    "classify_task_class",
    "environment_fingerprint",
]
