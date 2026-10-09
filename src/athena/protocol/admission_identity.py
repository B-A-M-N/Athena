"""Neutral canonical admitted-spec identity (audit F1).

A task ID identifies the same admitted work only when the immutable
authority-bearing contract is semantically identical. This module derives a
versioned fingerprint from the full admitted ``TaskSpec`` so a retrying
caller cannot silently change workspace, policy, budget, acceptance,
execution plan, or intent under one durable identity.

Mutable lifecycle bookkeeping (status, result, usage, timestamps) is excluded
from the identity. The protocol module owns the canonical definition; neither
the task manager nor the service API derives its own.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from athena.protocol.task_codec import encode_task_spec
from athena.protocol.tasks import AutonomyLevel, TaskSpec

__all__ = [
    "ADMISSION_IDENTITY_VERSION",
    "TaskIdentityConflict",
    "admission_fingerprint",
    "admission_fingerprint_v1",
    "parse_stored_fingerprint",
]

#: Bumped when the set of fields included in the identity changes.
ADMISSION_IDENTITY_VERSION = 2

_ADDED_TO_IDENTITY: tuple[str, ...] = (
    "id",
    "objective",
    "session_id",
    "parent_task_id",
    "acceptance_criteria",
    "context_refs",
    "workspace",
    "capability_policy",
    "model_policy",
    "resource_budget",
    "deadline",
    "delivery",
    "execution_plan",
    "work_intent",
)


class TaskIdentityConflict(ValueError):
    """Reusing a task ID with a different admitted work contract."""

    def __init__(self, task_id: str) -> None:
        super().__init__(
            f"task id {task_id!r} already identifies different admitted work "
            f"(admission-identity v{ADMISSION_IDENTITY_VERSION})"
        )
        self.task_id = task_id


def admission_fingerprint(spec: TaskSpec) -> str:
    """Return the canonical SHA-256 admission identity for a ``TaskSpec``.

    Mutable lifecycle bookkeeping is excluded by construction: only the
    authority-bearing fields listed in ``_ADDED_TO_IDENTITY`` and the resolved
    autonomy projection enter the fingerprint.  Other metadata is excluded
    because it is used for mutable intake phase markers, recovery markers,
    and bookkeeping state.
    """
    record = encode_task_spec(spec)
    identity: dict[str, Any] = {field: record.get(field) for field in _ADDED_TO_IDENTITY}
    raw_autonomy = spec.metadata.get("autonomy")
    try:
        identity["autonomy"] = AutonomyLevel(raw_autonomy) if raw_autonomy is not None else None
    except ValueError as exc:
        raise ValueError(f"invalid task autonomy: {raw_autonomy!r}") from exc
    identity["__admission_identity_version"] = ADMISSION_IDENTITY_VERSION
    canonical = json.dumps(identity, sort_keys=True, default=str)
    return f"v{ADMISSION_IDENTITY_VERSION}:{hashlib.sha256(canonical.encode()).hexdigest()}"


def admission_fingerprint_v1(spec: TaskSpec) -> str:
    """Return the legacy admission-identity v1 SHA-256 for ``TaskSpec``.

    Preserved for restart-safe legacy-row validation. v1 did not include the
    resolved autonomy projection in the identity payload; it relied on the
    durable autonomy column as a separate gate.
    """
    record = encode_task_spec(spec)
    identity: dict[str, Any] = {field: record.get(field) for field in _ADDED_TO_IDENTITY}
    identity["__admission_identity_version"] = 1
    canonical = json.dumps(identity, sort_keys=True, default=str)
    return f"v{ADMISSION_IDENTITY_VERSION}:{hashlib.sha256(canonical.encode()).hexdigest()}"


def parse_stored_fingerprint(stored: str) -> tuple[int, str]:
    """Decode a persisted fingerprint into ``(version, digest)``.

    Returns ``(0, "")`` for absent fingerprints. Version-prefixed forms are
    authoritative; a bare 64-character hex digest is treated as the original
    v1 encoding. Any other shape is corrupted and must not be trusted.
    """
    value = str(stored or "").strip()
    if not value:
        return (0, "")
    if value.startswith("v2:"):
        digest = value[len("v2:"):]
        return (2, digest) if len(digest) == 64 else (0, "")
    if value.startswith("v1:"):
        digest = value[len("v1:"):]
        return (1, digest) if len(digest) == 64 else (0, "")
    if len(value) == 64 and all(ch in "0123456789abcdef" for ch in value.lower()):
        return (1, value.lower())
    return (0, "")
