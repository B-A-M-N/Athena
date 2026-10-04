"""Skill selection (BUILDSPEC 67 progressive disclosure, BHV-105).

Selects a bounded set of relevant skills for a given task objective by ranking
truth / description relevance. Ensures only the selected SKILL.md bodies (not
every installed skill) are injected. This is the raised-relevance step between
"all skill metadata" and "selected SKILL.md".
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Sequence

from athena.skills.applicability import applies_to_context
from athena.skills.intent_declaration import (
    applicability as _applicability,
    athena_metadata as _athena_metadata,
    incompatible_intents as _incompatible_intents,
    intent_matches as _intent_matches,
)
from athena.skills.intent_classification import (
    classify_intents,
    classify_task_class,
    tokens as _tokens_fn,
)
from athena.skills.environment_identity import environment_fingerprint
from athena.skills.models import Skill, SkillSelectionRecord
from athena.skills.scoring import score_skill, selection_evidence, trigger_score
from athena.skills.selection_pass import SelectionPass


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

    def _pass(self) -> SelectionPass:
        return SelectionPass(
            min_score=self.min_score,
            applicable=self._applicable,
            score=self._score,
            evidence=self._evidence,
            tokens=self._tokens,
            environment_fingerprint=environment_fingerprint,
        )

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
        return await self._pass().run(
            task_objective=task_objective,
            available=available,
            limit=limit,
            task_context=task_context,
        )

    @staticmethod
    def _evidence(
        skill: Skill,
        objective_tokens: set[str],
        objective_intents: frozenset[str],
        score: float,
    ) -> tuple[str, ...]:
        return selection_evidence(
            skill,
            objective_tokens=objective_tokens,
            objective_intents=objective_intents,
            score=score,
            tokens=_tokens_fn,
            athena_metadata=_athena_metadata,
            intent_matches=_intent_matches,
        )

    @staticmethod
    def _score(
        skill: Skill, objective_tokens: set[str], objective_intents: frozenset[str]
    ) -> float:
        return score_skill(
            skill,
            objective_tokens=objective_tokens,
            objective_intents=objective_intents,
            tokens=_tokens_fn,
            athena_metadata=_athena_metadata,
            intent_matches=_intent_matches,
        )

    @staticmethod
    def _applicable(skill: Skill, context: Mapping[str, Any]) -> bool:
        """Apply explicit scope/prerequisite gates after keyword discovery."""
        context = {**context, "_skill_scope": getattr(skill, "scope", "global")}
        return applies_to_context(
            applicability=_applicability(skill),
            meta=_athena_metadata(skill),
            context=context,
            incompatible_intents=_incompatible_intents(skill),
            objective_intents=classify_intents(str(context.get("objective") or "")),
            objective_terms=set(_tokens_fn(str(context.get("objective") or ""))),
            tokenize=_tokens_fn,
        )

    @staticmethod
    def _trigger_score(trigger: str, objective_tokens: set[str]) -> float:
        return trigger_score(trigger, objective_tokens, _tokens_fn)

    @staticmethod
    def _tokens(text: str) -> list[str]:
        return _tokens_fn(text)


__all__ = [
    "SkillSelector",
    "classify_intents",
    "classify_task_class",
    "environment_fingerprint",
]
