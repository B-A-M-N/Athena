"""The bounded selection pass over one task's available skills.

Split out of :class:`~athena.skills.selector.SkillSelector` at a real
ownership boundary: the selector class is a thin facade over this pass.

The pass has three ordered stages, and the ordering is the contract:

1. **applicability** — a skill that fails a declared gate is not recorded at
   all, because it was never a candidate;
2. **scoring** — every applicable skill is scored and recorded as an
   opportunity, whether or not it clears the selection threshold;
3. **selection** — only then is a subset marked selected.

Running selection before recording would make "eligible but not selected"
indistinguishable from "never applicable".
"""

from __future__ import annotations

from functools import partial
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from athena.skills.intent_classification import classify_intents, classify_task_class
from athena.skills.intent_declaration import incompatible_intents
from athena.skills.opportunities import mark_selected, record_opportunity

__all__ = ["SelectionPass"]


class SelectionPass:
    """One bounded selection pass, parameterized by its projections.

    The scoring and applicability projections are injected rather than
    imported so this module stays independent of the selector facade.
    """

    __slots__ = (
        "_applicable",
        "_environment_fingerprint",
        "_incompatible",
        "_score",
        "_evidence",
        "_tokens",
        "min_score",
    )

    def __init__(
        self,
        *,
        min_score: float,
        applicable: Callable[[Any, Mapping[str, Any]], bool],
        score: Callable[[Any, set[str], frozenset[str]], float],
        evidence: Callable[[Any, set[str], frozenset[str], float], tuple[str, ...]],
        tokens: Callable[[str], Sequence[str]],
        environment_fingerprint: Callable[[Mapping[str, Any]], str],
    ) -> None:
        self.min_score = min_score
        self._applicable = applicable
        self._score = score
        self._evidence = evidence
        self._tokens = tokens
        self._environment_fingerprint = environment_fingerprint

    async def run(
        self,
        *,
        task_objective: str,
        available: Sequence[Any],
        limit: int,
        task_context: Mapping[str, Any] | None = None,
    ) -> tuple[tuple[Any, ...], list[Any]]:
        """Return selection decisions plus the selected skills."""
        context = dict(task_context or {})
        context.setdefault("objective", task_objective)
        if not task_objective:
            return (), []
        objective_tokens = set(self._tokens(task_objective))
        objective_intents = classify_intents(task_objective)
        benchmark_only = context.get("_skill_benchmark") is True
        task_class = classify_task_class(task_objective)
        environment = self._environment_fingerprint(context)
        scored: list[tuple[float, Any]] = []
        records: list[Any] = []
        for skill in available:
            if not self._applicable(skill, context):
                continue
            score = self._score(skill, objective_tokens, objective_intents)
            eligible = score >= self.min_score
            if eligible:
                scored.append((score, skill))
            records.append(
                record_opportunity(
                    skill,
                    score=score,
                    eligible=eligible,
                    task_class=task_class,
                    environment=environment,
                    evidence=partial(
                        self._evidence, skill, objective_tokens, objective_intents, score
                    ),
                )
            )
        scored.sort(key=lambda t: t[0], reverse=True)
        selected = self._choose(
            scored,
            objective_intents=objective_intents,
            limit=limit,
            benchmark=benchmark_only,
            context=context,
        )
        return mark_selected(records, selected), selected

    def _choose(
        self,
        scored: list[tuple[float, Any]],
        *,
        objective_intents: frozenset[str],
        limit: int,
        benchmark: bool,
        context: Mapping[str, Any],
    ) -> list[Any]:
        if not benchmark:
            return [skill for _score, skill in scored[:limit]]
        threshold = float(context.get("benchmark_relevance_threshold") or 0.0)
        chosen = [skill for score, skill in scored if score >= threshold][:limit]
        return [
            skill for skill in chosen if not (set(incompatible_intents(skill)) & objective_intents)
        ]
