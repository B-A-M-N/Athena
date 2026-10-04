"""Row codecs for durable skill-candidate records.

Split out of :mod:`athena.skills.lifecycle` at a real ownership boundary:
the lifecycle owns candidate state transitions; this module owns translating
between the durable row and the review projection.

Both directions are deliberately forgiving about *malformed* persisted JSON
and strict about *authority*: a corrupt envelope decodes to an empty value
rather than raising, but an unparseable trust class falls back to
``AGENT_CURATED`` rather than being trusted at some higher level.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from athena.protocol.messages import TrustClass
from athena.skills.candidate_model import SkillCandidate
from athena.skills.models import Skill

__all__ = ["candidate_from_record", "candidate_record"]


def _decode(raw: object, fallback):
    """Decode a persisted JSON column, falling back rather than raising."""
    try:
        return json.loads(str(raw))
    except (TypeError, ValueError):
        return fallback


def candidate_record(row: Mapping[str, Any]) -> dict[str, Any]:
    """Project a durable candidate row into its operator review shape."""
    draft = _decode(row.get("draft"), {})
    if not isinstance(draft, dict):
        draft = {}
    evidence = _decode(row.get("evidence"), [])
    metadata = _decode(row.get("metadata"), {})
    return {
        "id": str(row.get("id") or ""),
        "type": "skill",
        "name": str(row.get("name") or draft.get("name") or ""),
        "draft": draft,
        "source_task": str(row.get("source_task_id") or ""),
        "evidence": evidence if isinstance(evidence, list) else [],
        "observation_count": 1,
        "last_observed_at": row.get("updated_at"),
        "proposed_scope": draft.get("scope") or "user",
        "trust": draft.get("trust") or TrustClass.AGENT_CURATED.value,
        "conflicts": [],
        "required_action": "operator_review",
        "lifecycle_state": str(row.get("lifecycle_state") or "PENDING_REVIEW"),
        "rationale": str(row.get("rationale") or ""),
        "confidence": float(row.get("confidence") or 0.0),
        "promoted_skill_id": row.get("promoted_skill_id"),
        "target_skill": row.get("target_skill_id"),
        "target_skill_version": row.get("target_skill_version"),
        "metadata": metadata if isinstance(metadata, dict) else {},
    }


def candidate_from_record(row: Mapping[str, Any]) -> SkillCandidate:
    """Rebuild the typed candidate from its durable row."""
    raw = _decode(row.get("draft"), {})
    if not isinstance(raw, dict):
        raw = {}
    try:
        trust = TrustClass(str(raw.get("trust") or TrustClass.AGENT_CURATED.value))
    except ValueError:
        trust = TrustClass.AGENT_CURATED
    draft = Skill(
        id=str(raw.get("id") or ""),
        name=str(raw.get("name") or row.get("name") or ""),
        description=str(raw.get("description") or ""),
        body=str(raw.get("body") or ""),
        triggers=tuple(str(item) for item in raw.get("triggers") or ()),
        scope=str(raw.get("scope") or "user"),
        trust=trust,
        version=int(raw.get("version") or 1),
        metadata=dict(raw.get("metadata") or {}),
    )
    evidence = _decode(row.get("evidence"), [])
    return SkillCandidate(
        draft=draft,
        source_task_id=str(row.get("source_task_id") or ""),
        target_skill=(str(row["target_skill_id"]) if row.get("target_skill_id") else None),
        rationale=str(row.get("rationale") or ""),
        evidence=tuple(str(item) for item in evidence or ()),
        confidence=float(row.get("confidence") or 0.0),
        target_skill_version=(
            int(row["target_skill_version"])
            if row.get("target_skill_version") is not None
            else None
        ),
    )
