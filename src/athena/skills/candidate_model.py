"""The self-improvement draft proposed from a task transcript.

Split out of :mod:`athena.skills.models` at a real ownership boundary: the
skill model owns what an *active* skill is; this module owns what a *proposed*
one is.

The distinction matters because a candidate has a different lifecycle: it is
produced by the hot loop, must pass validation, and requires an explicit
promotion step before it can become an active skill. It is never silently
applied.

The candidate identifier is derived rather than assigned.  Candidate drafts
are immutable values, so deriving the id from source task, name, and content
lets the durable lifecycle upsert the same proposal after a retry or a
service restart without introducing a second mutable identity authority.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from athena.skills.models import Skill

__all__ = ["SkillCandidate"]


@dataclass(frozen=True)
class SkillCandidate:
    """A self-improvement draft (SPEC 26, BUILDSPEC 68)."""

    draft: Skill
    source_task_id: str
    target_skill: str | None
    rationale: str = ""
    evidence: tuple[str, ...] = ()
    confidence: float = 0.0
    promotion_hint: bool = True
    target_skill_version: int | None = None

    @property
    def propose_name(self) -> str:
        return self.draft.name

    @property
    def id(self) -> str:
        """Stable review identifier for this candidate.

        Derived from immutable draft content so the durable lifecycle can
        upsert the same proposal after a retry or restart without a second
        mutable identity authority.
        """
        payload = {
            "source_task_id": self.source_task_id,
            "name": self.draft.name,
            "body": self.draft.body,
            "version": self.draft.version,
        }
        digest = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        ).hexdigest()[:24]
        return f"skill_candidate_{digest}"
