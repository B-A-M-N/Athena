"""Neutral contracts for bounded, durable context digests.

Split out of :mod:`athena.protocol.context` at a real ownership boundary:
context.py owns the *block* and planning contracts a caller attaches to a
context, while this module owns the compiled-state digest -- its bounded
field shape, its durable record codec, and the store port the compiler
depends on.

The bounding is the point. A digest is the only compiled context that
survives into a later turn, so every field is truncated to a declared
maximum before it is stored. Keeping these apart from the block contracts
stops a digest-sizing change from silently re-scaling unrelated context
types.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Mapping, Protocol, Sequence

__all__ = ["ContextDigest", "ContextDigestStore", "row_to_digest"]


_DIGEST_FIELD_NAMES = (
    "objective",
    "constraints",
    "decisions",
    "completed_work",
    "pending_work",
    "files_resources",
    "runtime_state",
    "child_tasks",
    "evidence",
    "artifacts",
    "failures",
    "open_questions",
    "acceptance_state",
)
_MAX_DIGEST_FIELD_ITEMS = 8
_MAX_DIGEST_FIELD_TEXT = 600


@dataclass(frozen=True)
class ContextDigest:
    """Bounded, durable context state shared by compilers and repositories."""

    task_id: str
    session_id: str | None
    principal_id: str
    level: int
    parent_digest_id: str | None = None
    source_digest_ids: tuple[str, ...] = ()
    range_start_message_id: str | None = None
    range_end_message_id: str | None = None
    fields: Mapping[str, Any] = field(default_factory=dict)
    transcript_anchors: tuple[str, ...] = ()
    recovery_queries: tuple[str, ...] = ()
    id: str = ""
    created_at: str = ""
    updated_at: str = ""

    def normalized_fields(self) -> dict[str, Any]:
        result = {
            name: _bound_digest_field(self.fields.get(name, []), name=name)
            for name in _DIGEST_FIELD_NAMES
        }
        result["objective"] = str(result["objective"] or "")
        return result

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "task_id": self.task_id,
            "session_id": self.session_id,
            "principal_id": self.principal_id,
            "level": self.level,
            "parent_digest_id": self.parent_digest_id,
            "source_digest_ids": list(self.source_digest_ids),
            "range_start_message_id": self.range_start_message_id,
            "range_end_message_id": self.range_end_message_id,
            "fields": self.normalized_fields(),
            "transcript_anchors": list(self.transcript_anchors),
            "recovery_queries": list(self.recovery_queries),
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }


def _digest_json_list(value: Any) -> tuple[str, ...]:
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (TypeError, ValueError):
            return ()
    if not isinstance(value, Sequence) or isinstance(value, (bytes, bytearray)):
        return ()
    return tuple(str(item) for item in value if item)


def row_to_digest(row: Mapping[str, Any]) -> ContextDigest:
    try:
        fields = json.loads(row.get("fields") or "{}")
    except (TypeError, ValueError):
        fields = {}
    if not isinstance(fields, dict):
        fields = {}
    return ContextDigest(
        id=str(row.get("id") or ""),
        task_id=str(row.get("task_id") or ""),
        session_id=str(row.get("session_id")) if row.get("session_id") else None,
        principal_id=str(row.get("principal_id") or ""),
        level=int(row.get("level") or 0),
        parent_digest_id=(
            str(row.get("parent_digest_id")) if row.get("parent_digest_id") else None
        ),
        source_digest_ids=_digest_json_list(row.get("source_digest_ids")),
        range_start_message_id=(
            str(row.get("range_start_message_id")) if row.get("range_start_message_id") else None
        ),
        range_end_message_id=(
            str(row.get("range_end_message_id")) if row.get("range_end_message_id") else None
        ),
        fields=fields,
        transcript_anchors=_digest_json_list(row.get("transcript_anchors")),
        recovery_queries=_digest_json_list(row.get("recovery_queries")),
        created_at=str(row.get("created_at") or ""),
        updated_at=str(row.get("updated_at") or ""),
    )


def _bound_digest_field(value: Any, *, name: str) -> Any:
    if name == "objective":
        return str(value or "")[:1200]
    if isinstance(value, Mapping):
        return {
            str(key): _bound_digest_field(item, name="item")
            for key, item in list(value.items())[:_MAX_DIGEST_FIELD_ITEMS]
        }
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return [
            _bound_digest_field(item, name="item") for item in list(value)[:_MAX_DIGEST_FIELD_ITEMS]
        ]
    return str(value)[:_MAX_DIGEST_FIELD_TEXT] if value is not None else ""


class ContextDigestStore(Protocol):
    """Durable digest port injected into context compilation."""

    async def save(self, digest: Any) -> Any:
        """Persist one compiled-context digest."""

    async def latest_for_task(self, task_id: str, principal_id: str) -> Any:
        """Return the latest task-scoped digest, when present."""

    async def latest_for_session(self, session_id: str, principal_id: str) -> Any:
        """Return the latest session-scoped digest, when present."""
