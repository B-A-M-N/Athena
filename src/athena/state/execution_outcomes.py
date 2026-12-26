"""Durable, idempotent ingestion of external-execution outcomes.

One authoritative record per delivery identity (AVI-R87-012). Athena remains
the authority over how an accepted outcome becomes conversation memory; this
store only guarantees that the delivered fact is durable, bound to its
originating task, and reconcilable:

- an identical redelivery of the same ``outcome_id`` returns the ORIGINAL
  receipt (idempotent by construction);
- a redelivery with the same ``outcome_id`` but different content is a
  CONFLICT and is refused — an outcome identity is never rewritten;
- the record carries the originating task, proposal and Aviarchy execution
  identity, so the conversational context can correlate it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from athena.protocol.messages import utcnow
from athena.state.database import Database

__all__ = [
    "ExecutionOutcomeStore",
    "ExecutionOutcomeConflict",
    "ExecutionProposalStore",
    "ExecutionProposalUnknown",
    "ExecutionProposalConflict",
    "ExecutionTransitionStore",
    "ExecutionTransitionConflict",
]


def _content_digest(payload: dict[str, Any]) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


class ExecutionProposalUnknown(Exception):
    """The outcome names a proposal/task relationship that was never admitted."""


class ExecutionProposalStore:
    """Durable proposal-to-execution correlation (AVI-R88-012 / AVI-R89-010).

    The integration registers each proposal it admitted against the
    originating Athena task BEFORE outcomes may be ingested; ingestion
    resolves this exact relationship — an outcome directed at an
    unrelated task or proposal is refused even when the task exists.

    AVI-R89-010: the relationship is IMMUTABLE. Registering the same
    proposal, task and execution relationship is an idempotent no-op;
    registering an existing proposal against different work is an
    explicit conflict. A silent execution-id replacement is impossible.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    async def register(
        self,
        *,
        proposal_id: str,
        task_id: str,
        execution_id: str | None,
    ) -> dict[str, Any]:
        """Register (or idempotently adopt) the proposal relationship.

        Returns the relationship ACTUALLY committed by the repository —
        never a reconstruction from the request. A conflicting task or
        execution identity raises :class:`ExecutionProposalConflict`.
        """
        now = utcnow().isoformat()
        async with self._db.transaction(mode="IMMEDIATE") as db:
            row = await db.fetch_one_raw(
                "SELECT * FROM execution_proposals WHERE proposal_id = ?",
                (proposal_id,),
            )
            if row is not None:
                existing = dict(row)
                if existing.get("task_id") != task_id:
                    raise ExecutionProposalConflict(
                        f"proposal {proposal_id!r} is already registered against task "
                        f"{existing.get('task_id')!r}, not {task_id!r}; a proposal relationship is immutable"
                    )
                if (
                    existing.get("execution_id") is not None
                    and execution_id is not None
                    and existing["execution_id"] != execution_id
                ):
                    raise ExecutionProposalConflict(
                        f"proposal {proposal_id!r} is already bound to execution "
                        f"{existing.get('execution_id')!r}, not {execution_id!r}; "
                        "a bound execution identity is immutable"
                    )
                return existing
            await db.execute_raw(
                "INSERT INTO execution_proposals("
                "proposal_id, task_id, execution_id, admitted_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?)",
                (proposal_id, task_id, execution_id, now, now),
            )
        return {
            "proposal_id": proposal_id,
            "task_id": task_id,
            "execution_id": execution_id,
            "admitted_at": now,
            "updated_at": now,
        }

    async def resolve(self, proposal_id: str) -> dict[str, Any] | None:
        row = await self._db.fetch_one(
            "SELECT * FROM execution_proposals WHERE proposal_id = ?",
            (proposal_id,),
        )
        return dict(row) if row is not None else None


class ExecutionProposalConflict(Exception):
    """A proposal was registered against different work (AVI-R89-010)."""


class ExecutionOutcomeConflict(Exception):
    """The same outcome identity was reused with different content."""


class ExecutionTransitionConflict(Exception):
    """A contradictory terminal transition was refused (AVI-R89-009)."""


#: AVI-R89-009: terminal dispositions close the execution's lifecycle.
_TERMINAL_DISPOSITIONS = frozenset({"completed", "failed", "cancelled"})
#: The unresolved lifecycle record; a later confirmed terminal transition
#: legitimately follows it.
_UNRESOLVED_DISPOSITIONS = frozenset({"outcome-unknown"})

_ALLOWED_TRANSITION_DISPOSITIONS = _TERMINAL_DISPOSITIONS | _UNRESOLVED_DISPOSITIONS


def _transition_digest(payload: dict[str, Any]) -> str:
    return _content_digest(payload)


def _decode_transition(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "transition_id": row["transition_id"],
        "execution_id": row["execution_id"],
        "task_id": row["task_id"],
        "proposal_id": row.get("proposal_id"),
        "sequence": row["sequence"],
        "disposition": row["disposition"],
        "summary": row.get("summary"),
        "evidence": json.loads(row.get("evidence") or "[]"),
        "artifacts": json.loads(row.get("artifacts") or "[]"),
        "received_at": row.get("received_at"),
        "created_at": row.get("created_at"),
    }


class ExecutionTransitionStore:
    """AVI-R89-009: immutable monotonic execution-state transitions.

    Execution identity and outcome-transition identity are SEPARATE. Each
    transition carries its own immutable ``transition_id``; transitions
    are sequence-ordered per execution:

    - an identical transition replay returns the ORIGINAL receipt;
    - a different content under the same transition id is a CONFLICT;
    - a valid unresolved→terminal transition is accepted as a NEW event;
    - a transition AFTER a terminal one is refused (the lifecycle is
      closed — no overwrite, no reopening);
    - two contradictory terminal transitions (e.g. completed then failed)
      are refused.
    """

    def __init__(self, db: Database) -> None:
        self._db = db

    async def record(
        self,
        *,
        transition_id: str,
        execution_id: str,
        task_id: str,
        proposal_id: str | None,
        disposition: str,
        summary: str | None,
        evidence: Any,
        artifacts: Any,
    ) -> tuple[dict[str, Any], bool]:
        """Durably record one execution-state transition.

        Returns ``(receipt, created)``. Raises
        :class:`ExecutionTransitionConflict` for a contradictory
        transition (replay under different content, post-terminal
        transition, or contradictory terminal states).
        """
        if disposition not in _ALLOWED_TRANSITION_DISPOSITIONS:
            raise ValueError(f"unsupported disposition {disposition!r}")
        evidence_json = json.dumps(list(evidence or []), default=str)
        artifacts_json = json.dumps(list(artifacts or []), default=str)
        digest = _transition_digest(
            {
                "execution_id": execution_id,
                "task_id": task_id,
                "proposal_id": proposal_id,
                "disposition": disposition,
                "summary": summary,
                "evidence": evidence,
                "artifacts": artifacts,
            }
        )
        now = utcnow().isoformat()
        async with self._db.transaction(mode="IMMEDIATE") as db:
            existing = await db.fetch_one_raw(
                "SELECT * FROM execution_outcome_transitions WHERE transition_id = ?",
                (transition_id,),
            )
            if existing is not None:
                decoded = _decode_transition(existing)
                if str(existing.get("content_digest")) != digest:
                    raise ExecutionTransitionConflict(
                        f"transition {transition_id!r} was already delivered with different content; "
                        "a transition identity is never rewritten"
                    )
                return decoded, False
            history = await db.fetch_all_raw(
                "SELECT * FROM execution_outcome_transitions WHERE execution_id = ? ORDER BY sequence ASC",
                (execution_id,),
            )
            terminal_seen = any(row["disposition"] in _TERMINAL_DISPOSITIONS for row in history)
            if terminal_seen:
                raise ExecutionTransitionConflict(
                    f"execution {execution_id!r} already reached a confirmed terminal outcome; "
                    "the lifecycle is closed and accepts no further transitions"
                )
            incoming_terminal = disposition in _TERMINAL_DISPOSITIONS
            if incoming_terminal:
                for row in history:
                    if row["disposition"] in _TERMINAL_DISPOSITIONS:
                        raise ExecutionTransitionConflict(
                            f"execution {execution_id!r} was already terminal ({row['disposition']}); "
                            f"a contradictory terminal transition ({disposition}) is refused"
                        )
            sequence = len(history)
            await db.execute_raw(
                "INSERT INTO execution_outcome_transitions("
                "transition_id, execution_id, task_id, proposal_id, sequence, disposition, summary, "
                "evidence, artifacts, content_digest, received_at, created_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    transition_id, execution_id, task_id, proposal_id, sequence,
                    disposition, summary, evidence_json, artifacts_json, digest, now, now,
                ),
            )
        receipt = {
            "transition_id": transition_id,
            "execution_id": execution_id,
            "task_id": task_id,
            "proposal_id": proposal_id,
            "sequence": sequence,
            "disposition": disposition,
            "summary": summary,
            "evidence": json.loads(evidence_json),
            "artifacts": json.loads(artifacts_json),
            "received_at": now,
            "created_at": now,
        }
        return receipt, True

    async def history(self, execution_id: str) -> list[dict[str, Any]]:
        rows = await self._db.fetch_all(
            "SELECT * FROM execution_outcome_transitions WHERE execution_id = ? ORDER BY sequence ASC",
            (execution_id,),
        )
        return [_decode_transition(row) for row in rows]

    async def latest(self, execution_id: str) -> dict[str, Any] | None:
        rows = await self._db.fetch_all(
            "SELECT * FROM execution_outcome_transitions WHERE execution_id = ? ORDER BY sequence DESC LIMIT 1",
            (execution_id,),
        )
        return _decode_transition(rows[0]) if rows else None

    async def latest_for_task(self, task_id: str) -> dict[str, Any] | None:
        rows = await self._db.fetch_all(
            "SELECT * FROM execution_outcome_transitions WHERE task_id = ? ORDER BY created_at DESC LIMIT 1",
            (task_id,),
        )
        return _decode_transition(rows[0]) if rows else None


def _decode(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "outcome_id": row["outcome_id"],
        "task_id": row["task_id"],
        "proposal_id": row.get("proposal_id"),
        "execution_id": row.get("execution_id"),
        "disposition": row["disposition"],
        "summary": row.get("summary"),
        "evidence": json.loads(row.get("evidence") or "[]"),
        "artifacts": json.loads(row.get("artifacts") or "[]"),
        "received_at": row.get("received_at"),
        "created_at": row.get("created_at"),
        # AVI-R88-011: publication-pending reconciliation state.
        "event_published": bool(row.get("event_published")),
    }


class ExecutionOutcomeStore:
    """One receipt per outcome identity; idempotent redelivery, conflict refusal."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def ingest(
        self,
        *,
        outcome_id: str,
        task_id: str,
        proposal_id: str | None,
        execution_id: str | None,
        disposition: str,
        summary: str | None,
        evidence: Any,
        artifacts: Any,
    ) -> tuple[dict[str, Any], bool]:
        """Durably record one outcome. Returns ``(receipt, created)``.

        ``created`` is False when the identity was already recorded: the
        original receipt is returned unchanged for identical content and an
        :class:`ExecutionOutcomeConflict` is raised for different content.
        """
        evidence_json = json.dumps(list(evidence or []), default=str)
        artifacts_json = json.dumps(list(artifacts or []), default=str)
        digest = _content_digest(
            {
                "task_id": task_id,
                "proposal_id": proposal_id,
                "execution_id": execution_id,
                "disposition": disposition,
                "summary": summary,
                "evidence": evidence,
                "artifacts": artifacts,
            }
        )
        now = utcnow().isoformat()

        async with self._db.transaction() as db:
            row = await db.fetch_one_raw(
                "SELECT * FROM execution_outcomes WHERE outcome_id = ?",
                (outcome_id,),
            )
            if row is not None:
                existing = _decode(row)
                if str(row.get("content_digest")) != digest:
                    raise ExecutionOutcomeConflict(
                        f"outcome {outcome_id!r} was already delivered with different content; "
                        "an outcome identity is never rewritten"
                    )
                return existing, False
            await db.execute_raw(
                "INSERT INTO execution_outcomes("
                "outcome_id, task_id, proposal_id, execution_id, disposition, summary, "
                "evidence, artifacts, content_digest, received_at, created_at, updated_at"
                ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    outcome_id,
                    task_id,
                    proposal_id,
                    execution_id,
                    disposition,
                    summary,
                    evidence_json,
                    artifacts_json,
                    digest,
                    now,
                    now,
                    now,
                ),
            )
        receipt = {
            "outcome_id": outcome_id,
            "task_id": task_id,
            "proposal_id": proposal_id,
            "execution_id": execution_id,
            "disposition": disposition,
            "summary": summary,
            "evidence": json.loads(evidence_json),
            "artifacts": json.loads(artifacts_json),
            "received_at": now,
            "created_at": now,
        }
        return receipt, True

    async def get(self, outcome_id: str) -> dict[str, Any] | None:
        row = await self._db.fetch_one(
            "SELECT * FROM execution_outcomes WHERE outcome_id = ?",
            (outcome_id,),
        )
        return _decode(row) if row is not None else None

    async def list_for_task(self, task_id: str) -> list[dict[str, Any]]:
        rows = await self._db.fetch_all(
            "SELECT * FROM execution_outcomes WHERE task_id = ? ORDER BY created_at ASC",
            (task_id,),
        )
        return [_decode(row) for row in rows]

    async def list_publication_pending(self) -> list[dict[str, Any]]:
        """Outcomes whose visibility event has NOT been committed yet
        (AVI-R88-011). Reconciliation retries the publication until the
        event exists — a durably stored outcome must never remain
        permanently invisible to Athena's conversational context."""
        rows = await self._db.fetch_all(
            "SELECT * FROM execution_outcomes WHERE event_published = 0 ORDER BY created_at ASC",
            (),
        )
        return [_decode(row) for row in rows]

    async def mark_event_published(self, outcome_id: str) -> bool:
        """Record that the outcome's visibility event is durably committed."""
        cursor = await self._db.execute(
            "UPDATE execution_outcomes SET event_published = 1, updated_at = ? "
            "WHERE outcome_id = ? AND event_published = 0",
            (utcnow().isoformat(), outcome_id),
        )
        return cursor.rowcount == 1
