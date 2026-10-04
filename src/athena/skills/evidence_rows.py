"""Durable ``skill_evidence`` row construction for selection and outcome.

Split out of :class:`~athena.skills.lifecycle.SkillLifecycle` at a real
ownership boundary: the lifecycle owns skill state transitions; this module
owns the append-only evidence rows that qualify those transitions.

The evidence contract that matters:

* **Selection evidence is a qualification record, never authority.** It
  contains no task transcript and no tool arguments, and it never activates a
  skill.
* **Outcome evidence records task outcome and verification state**, while the
  skill metadata stays a compact ranking signal.  Cancellation is preserved
  rather than folded into success or failure.
* Rows are addressed by ``(skill_id, version)``, so an outcome always lands on
  the exact revision that was applied.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from athena.protocol.ids import new_id
from athena.protocol.messages import utcnow

__all__ = ["SELECTION_COLUMNS", "OUTCOME_COLUMNS", "outcome_row", "selection_row"]

#: Column list shared by both evidence kinds.
_EVIDENCE_COLUMNS = (
    "id, skill_id, version, task_id, task_class, "
    "environment_fingerprint, evidence_kind, outcome, passed, "
    "cancelled, verified, materially_contributed, payload, created_at"
)
SELECTION_COLUMNS = _EVIDENCE_COLUMNS
OUTCOME_COLUMNS = _EVIDENCE_COLUMNS


def _params(
    *,
    skill_id: str,
    version: int,
    task_id: str | None,
    task_class: str,
    environment_fingerprint: str,
    kind: str,
    outcome: str,
    passed: bool | None,
    cancelled: bool,
    verified: bool | None,
    materially_contributed: bool | None,
    payload: Mapping[str, Any],
) -> tuple:
    return (
        new_id("skill_evidence"),
        skill_id,
        version,
        str(task_id or ""),
        str(task_class or "unknown"),
        str(environment_fingerprint or ""),
        kind,
        outcome,
        passed,
        cancelled,
        verified,
        materially_contributed,
        json.dumps(dict(payload), sort_keys=True),
        utcnow().isoformat(),
    )


def selection_row(record: Mapping[str, Any], *, task_id: str) -> tuple | None:
    """Build one append-only selection evidence row.

    Returns ``None`` for a record that does not identify a skill revision, so
    a malformed opportunity is skipped rather than persisted as noise.
    """
    skill_id = str(record.get("skill_id") or "").strip()
    if not skill_id:
        return None
    try:
        version = int(record.get("version") or 1)
    except (TypeError, ValueError):
        return None
    selected = bool(record.get("selected"))
    payload = {
        "record_kind": "skill_selection",
        "skill_id": skill_id,
        "version": version,
        "task_id": str(task_id),
        "task_class": str(record.get("task_class") or "general"),
        "environment_fingerprint": str(record.get("environment_fingerprint") or ""),
        "score": float(record.get("score") or 0.0),
        "applicable": bool(record.get("applicable")),
        "selected": selected,
        "reason": str(record.get("reason") or ""),
        "evidence": [str(item) for item in (record.get("evidence") or ())],
    }
    return _params(
        skill_id=skill_id,
        version=version,
        task_id=task_id,
        task_class=str(payload["task_class"]),
        environment_fingerprint=str(payload["environment_fingerprint"]),
        kind="selection",
        outcome="selected" if selected else "eligible",
        passed=None,
        cancelled=False,
        verified=None,
        materially_contributed=None,
        payload=payload,
    )


def outcome_row(
    *,
    skill_id: str,
    version: int,
    task_id: str | None,
    task_class: str,
    environment_fingerprint: str,
    outcome_kind: str,
    passed: bool | None,
    cancelled: bool,
    verified: bool,
    materially_contributed: bool | None,
    failure: Mapping[str, Any] | None,
) -> tuple:
    """Build one append-only outcome evidence row."""
    return _params(
        skill_id=skill_id,
        version=version,
        task_id=task_id,
        task_class=task_class,
        environment_fingerprint=environment_fingerprint,
        kind="outcome",
        outcome=outcome_kind,
        passed=passed,
        cancelled=cancelled,
        verified=verified,
        materially_contributed=materially_contributed,
        payload={"failure": dict(failure or {})},
    )


def selection_rows(records: Sequence[Mapping[str, Any]], *, task_id: str) -> list[tuple]:
    """Build every well-formed selection row, skipping malformed records."""
    rows = []
    for record in records:
        row = selection_row(record, task_id=task_id)
        if row is not None:
            rows.append(row)
    return rows
