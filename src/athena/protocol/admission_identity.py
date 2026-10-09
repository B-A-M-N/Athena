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

__all__ = ["ADMISSION_IDENTITY_VERSION", "TaskIdentityConflict", "admission_fingerprint"]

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
    return hashlib.sha256(canonical.encode()).hexdigest()
