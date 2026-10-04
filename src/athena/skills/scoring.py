"""Deterministic relevance scoring and evidence projection for skills.

Split out of :class:`~athena.skills.selector.SkillSelector` at a real
ownership boundary: the selector decides which skills apply; this module
scores and explains one skill against one objective.

The scoring rules are bounded on purpose, and one of them is load-bearing:

* **Proposal confidence is not reliability.** Verified reuse adds a small
  bonus, but exact observed *failures* subtract a larger one, so a plausible
  skill that has repeatedly done harm loses preference instead of staying
  selected forever.
* Contributions are capped, so a skill cannot win on volume of history alone.
* Every score carries its evidence labels, so a decision can be explained
  rather than taken on trust.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

__all__ = ["score_skill", "selection_evidence", "trigger_score"]

#: Caps on how much observed history may move a score.
_MAX_VERIFIED_BONUS = 3.0
_VERIFIED_WEIGHT = 0.25
_MAX_FAILED_PENALTY = 4.0
_FAILED_WEIGHT = 0.75

#: Intent match contributes a fixed bump on top of lexical evidence.
_INTENT_BONUS = 2.0

#: Per-token overlap between a skill description and the objective.
_OVERLAP_WEIGHT = 1.0


#: An exact trigger match is the strongest single signal.
_EXACT_TRIGGER_SCORE = 3.0

#: A partial trigger match earns this fraction of the exact score.
_PARTIAL_TRIGGER_WEIGHT = 1.5


def trigger_score(
    trigger: str,
    objective_tokens: set[str],
    tokens: Callable[[str], Sequence[str]],
) -> float:
    """Score one declared trigger against the objective's tokens."""
    trigger_l = trigger.lower().strip()
    if trigger_l in objective_tokens:
        return _EXACT_TRIGGER_SCORE
    parts = set(tokens(trigger_l))
    if not parts:
        return 0.0
    return _PARTIAL_TRIGGER_WEIGHT * (len(parts & objective_tokens) / len(parts))


def score_skill(
    skill: Any,
    *,
    objective_tokens: set[str],
    objective_intents: frozenset[str],
    tokens: Callable[[str], Sequence[str]],
    athena_metadata: Callable[[Any], Mapping[str, Any]],
    intent_matches: Callable[[Any, frozenset[str]], frozenset[str]],
) -> float:
    """Relevance score for one skill against one objective."""
    score = 0.0
    skill_tokens = set(tokens(skill.description))
    for trigger in skill.triggers:
        score += trigger_score(trigger, objective_tokens, tokens)
    overlap = len(skill_tokens & objective_tokens)
    if overlap:
        score += _OVERLAP_WEIGHT * overlap
    evidence = athena_metadata(skill).get("evidence") or {}
    score += (
        min(float(evidence.get("verified_reuses") or 0), _MAX_VERIFIED_BONUS) * _VERIFIED_WEIGHT
    )
    # Proposal confidence is not reliability.  Exact observed failures must
    # reduce preference, otherwise a plausible but repeatedly harmful skill
    # remains selected forever.
    score -= min(float(evidence.get("failed_reuses") or 0), _MAX_FAILED_PENALTY) * _FAILED_WEIGHT
    score += _INTENT_BONUS if intent_matches(skill, objective_intents) else 0.0
    return score


def selection_evidence(
    skill: Any,
    *,
    objective_tokens: set[str],
    objective_intents: frozenset[str],
    score: float,
    tokens: Callable[[str], Sequence[str]],
    athena_metadata: Callable[[Any], Mapping[str, Any]],
    intent_matches: Callable[[Any, frozenset[str]], frozenset[str]],
) -> tuple[str, ...]:
    """Explainable labels for one scored skill."""
    trigger_hits = tuple(
        trigger
        for trigger in skill.triggers
        if trigger_score(trigger, objective_tokens, tokens) > 0
    )
    metadata = athena_metadata(skill).get("evidence") or {}
    evidence = [f"trigger_matches:{trigger}" for trigger in trigger_hits]
    if metadata.get("verified_reuses"):
        evidence.append(f"verified_reuses:{int(metadata['verified_reuses'])}")
    if metadata.get("failed_reuses"):
        evidence.append(f"failed_reuses:{int(metadata['failed_reuses'])}")
    evidence.extend(
        f"intent_matches:{intent}" for intent in sorted(intent_matches(skill, objective_intents))
    )
    evidence.append(f"score:{score:.6f}")
    return tuple(evidence)
