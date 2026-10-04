"""Skill data model.

Skills are instruction bundles injected into context (NOT executable
capabilities) per BUILDSPEC sections 65-68. A :class:`Skill` is the parsed,
validated representation of a portable ``SKILL.md``; a :class:`SkillCandidate`
is a self-improvement draft proposed from a task transcript; that draft type lives in
:mod:.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from athena.protocol.messages import Provenance, TrustClass


@dataclass(frozen=True)
class Skill:
    """A validated, injectable skill.

    ``body`` is the markdown instruction text the model reads. ``metadata``
    carries backend-agnostic extras (scope, owner, tags) and is NOT part of the
    authoritative instruction content.
    """

    id: str
    name: str
    description: str
    body: str
    triggers: tuple[str, ...] = ()
    scope: str = "user"
    trust: TrustClass = TrustClass.AGENT_CURATED
    version: int = 1
    path: str | None = None
    source: Provenance | None = None
    enabled: bool = True
    metadata: Mapping[str, Any] = field(default_factory=dict)

    def describe(self) -> str:
        """One-line progressive-disclosure summary (BUILDSPEC 67)."""
        if not self.description:
            return self.name
        return f"{self.name} · {self.description}"


@dataclass(frozen=True)
class SkillSelectionRecord:
    """One deterministic skill selection decision and its evidence.

    This is selection evidence, not a claim that the skill caused the task
    outcome.  The task class and environment fingerprint make reuse evidence
    comparable across held-out tasks without storing task content.
    """

    skill_id: str
    version: int
    task_class: str
    environment_fingerprint: str
    score: float
    applicable: bool
    selected: bool
    reason: str
    evidence: tuple[str, ...] = ()

    def to_record(self) -> dict[str, Any]:
        return {
            "skill_id": self.skill_id,
            "version": self.version,
            "task_class": self.task_class,
            "environment_fingerprint": self.environment_fingerprint,
            "score": round(float(self.score), 6),
            "applicable": self.applicable,
            "selected": self.selected,
            "reason": self.reason,
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()


__all__ = ["Skill", "SkillSelectionRecord", "ValidationResult"]
