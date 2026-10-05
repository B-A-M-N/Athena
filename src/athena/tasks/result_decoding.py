"""Decoding durable task rows back into protocol result objects.

Split out of :mod:`athena.tasks.manager` at a real ownership boundary: the
manager owns task state transitions; this module owns turning a stored row back
into the typed objects the protocol promises.

Two behaviours are about surviving imperfect storage rather than reading it:

* **A column may be JSON text or an already-decoded list.** Both shapes are
  accepted everywhere, because a row written by an older build, an in-memory
  test double, and a fresh write all legitimately differ. Decoding is
  best-effort: malformed JSON yields an empty tuple rather than raising, so one
  corrupt column cannot make an entire task row unreadable.
* **A missing terminal status is inferred, never invented.** ``result_status``
  is the authority; the task's current status is consulted only when it is
  already terminal. A row mid-flight therefore decodes to no result rather than
  to a premature terminal one.

Usage accounting reports ``cost_known`` separately from ``cost_usd``: a cost
of zero because nothing was spent is not the same as a cost of zero because
the provider did not report one, and the caller has to be able to tell.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any

from athena.protocol.tasks import (
    ContextRef,
    TERMINAL_STATUSES,
    TaskResult,
    TaskStatus,
    UsageSummary,
)

__all__ = [
    "autonomy_value",
    "budget_usage_payload",
    "decode_artifact_refs",
    "decode_context_refs",
    "decode_mutation_refs",
    "decode_result",
]


def decode_context_refs(raw: Any) -> tuple[ContextRef, ...]:
    import json as _json

    if not raw:
        return ()
    try:
        items = raw if isinstance(raw, list) else _json.loads(raw)
    except ValueError:
        return ()
    return tuple(
        ContextRef(
            kind=i.get("kind", "session"),
            ref=i.get("ref", ""),
            source_id=i.get("source_id"),
            summary=i.get("summary"),
            mime_type=i.get("mime_type"),
        )
        for i in items
    )


def decode_artifact_refs(raw: Any) -> tuple:
    from athena.protocol.artifacts import ArtifactRef
    import json as _json

    if not raw:
        return ()
    try:
        items = raw if isinstance(raw, list) else _json.loads(raw)
    except ValueError:
        return ()
    out = []
    for i in items:
        if isinstance(i, ArtifactRef):
            out.append(i)
        elif isinstance(i, dict):
            out.append(
                ArtifactRef(
                    id=i.get("id", ""),
                    uri=i.get("uri", ""),
                    hash=i.get("hash"),
                    mime_type=i.get("mime_type"),
                    size=i.get("size"),
                    producer=i.get("producer"),
                    task_id=i.get("task_id"),
                    metadata=i.get("metadata") or {},
                )
            )
    return tuple(out)


def decode_mutation_refs(raw: Any) -> tuple:
    from athena.protocol.tasks import MutationRef
    import json as _json

    if not raw:
        return ()
    try:
        items = raw if isinstance(raw, list) else _json.loads(raw)
    except ValueError:
        return ()
    return tuple(
        MutationRef(
            id=i.get("id", ""),
            resource=i.get("resource", ""),
            operation=i.get("operation", ""),
            reversible=bool(i.get("reversible", False)),
        )
        for i in items
    )


def decode_result(row: dict[str, Any]) -> TaskResult | None:
    status = row.get("result_status")
    if not status:
        current = row.get("status")
        status = current if current and current in TERMINAL_STATUSES else None
    if not status:
        return None
    import json as _json

    usage = (
        row["usage"]
        if isinstance(row.get("usage"), dict)
        else (_json.loads(row["usage"]) if row.get("usage") else {})
    )
    return TaskResult(
        task_id=row["id"],
        status=TaskStatus(status),
        summary=row.get("summary") or "",
        evidence=decode_context_refs(row.get("evidence")),
        artifacts=decode_artifact_refs(row.get("artifacts")),
        mutations=decode_mutation_refs(row.get("mutations")),
        unresolved=tuple(row["unresolved"])
        if isinstance(row.get("unresolved"), (list, tuple))
        else (tuple(_json.loads(row["unresolved"])) if row.get("unresolved") else ()),
        usage=UsageSummary(
            input_tokens=int(usage.get("input_tokens", 0)),
            output_tokens=int(usage.get("output_tokens", 0)),
            model_calls=int(usage.get("model_calls", 0)),
            cost_usd=(
                Decimal(str(usage["cost_usd"]))
                if usage.get("cost_usd") is not None
                else Decimal("0")
            ),
            cost_known=bool(usage.get("cost_known", usage.get("cost_usd") is not None)),
            duration_ms=int(usage.get("duration_ms", 0)),
            executions=int(usage.get("executions", 0)),
            mutations=int(usage.get("mutations", 0)),
        ),
    )


def autonomy_value(spec: Any) -> str:
    """Return the durable autonomy label from task metadata.

    Kept beside the other durable-task serializers so the lifecycle manager
    remains a transition authority rather than a serializer owner.
    """

    meta = getattr(spec, "metadata", None) or {}
    value = meta.get("autonomy")
    if callable(value):
        try:
            return str(value)
        except Exception:
            return "supervised"
    return str(value or "supervised")


def budget_usage_payload(usage: Any) -> dict[str, Any]:
    """Return the canonical durable usage document for a protocol result."""
    return {
        "input_tokens": usage.input_tokens,
        "output_tokens": usage.output_tokens,
        "model_calls": usage.model_calls,
        "cost_usd": str(usage.cost_usd) if usage.cost_known else None,
        "cost_known": usage.cost_known,
        "duration_ms": usage.duration_ms,
        "executions": usage.executions,
        "mutations": usage.mutations,
    }
