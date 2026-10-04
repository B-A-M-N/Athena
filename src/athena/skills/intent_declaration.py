"""Reading a skill's declared intents and applicability metadata.

Split out of :mod:`athena.skills.selector` at a real ownership boundary:
the selector decides what to offer; this module says what a skill *declared*
about itself.

Two rules matter here:

* **a declaration wins over inference.** ``_effective_intents`` only falls
  back to classifying the skill's own text when the skill declares nothing,
  so an explicit declaration is never second-guessed by keyword inference.
* **case is folded consistently.** Intent labels are compared casefolded, so
  ``Debugging`` and ``debugging`` are the same intent.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.skills.intent_classification import classify_intents

__all__ = [
    "applicability",
    "athena_metadata",
    "declared_intents",
    "effective_intents",
    "incompatible_intents",
    "intent_matches",
]


def athena_metadata(skill: Any) -> Mapping[str, Any]:
    """The skill's `athena` metadata block, or an empty mapping."""
    raw = skill.metadata.get("athena") if isinstance(skill.metadata, Mapping) else None
    return raw if isinstance(raw, Mapping) else {}


def applicability(skill: Any) -> Mapping[str, Any]:
    """The skill's declared applicability block, or an empty mapping."""
    block = athena_metadata(skill).get("applicability")
    return block if isinstance(block, Mapping) else {}


def declared_intents(skill: Any, key: str) -> frozenset[str]:
    """Read one declared intent set, preferring applicability over metadata."""
    values = applicability(skill).get(key) or athena_metadata(skill).get(key)
    return frozenset(str(value).casefold() for value in (values or ()))


def incompatible_intents(skill: Any) -> frozenset[str]:
    """Intents this skill must never be offered for."""
    return declared_intents(skill, "incompatible_intents")


def effective_intents(skill: Any) -> frozenset[str]:
    """Declared intents, or an inference from the skill's own text.

    A declaration always wins; classification is only a fallback for skills
    that declare nothing.
    """
    declared = declared_intents(skill, "supported_intents")
    if declared:
        return declared
    text = " ".join((skill.name, skill.description, *skill.triggers))
    return classify_intents(text)


def intent_matches(skill: Any, objective_intents: frozenset[str]) -> frozenset[str]:
    """Which of the objective's intents this skill actually serves."""
    return effective_intents(skill) & objective_intents
