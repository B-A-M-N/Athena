"""AVI-R88-003/004: atomic, exact client submission identity for task intake.

One row per ``(principal_id, submission_id)``. The binding, its canonical
request digest and the bound task are committed in ONE transaction with
the task's admission, so:

- a crash between task creation and binding cannot leave an admitted task
  without its identity (the binding is part of the same transaction);
- two concurrent submissions with the same identity cannot both create
  tasks (the unique primary key arbitrates: the first commit wins, the
  second adopts the original or conflicts).

AVI-R90-004: the binding also carries the durable claim state for
task-intake ownership (``claim_state`` / ``claim_generation``): a waiting
duplicate never takes over admission merely because its wait timed out.
The exclusive admission right transfers only through a transactional
compare-and-swap on this row, via the reconciliation entrypoint.

The legacy metadata ``_submission_id`` projection may remain for
diagnostics; THIS table is the authoritative identity index.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any, Mapping

from athena.protocol.messages import utcnow
from athena.state.database import Database

__all__ = ["SubmissionBindingStore", "SubmissionIdentityConflict"]


class SubmissionIdentityConflict(Exception):
    """The submission identity is already bound to DIFFERENT work."""


def request_digest(payload: Mapping[str, Any]) -> str:
    """The canonical request digest: sha256 over sorted-key canonical JSON."""
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _decode(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "principal_id": row["principal_id"],
        "submission_id": row["submission_id"],
        "request_digest": row["request_digest"],
        "task_id": row["task_id"],
        "admitted": bool(row.get("admitted")),
        "claim_state": row.get("claim_state") or ("admitted" if row.get("admitted") else "reserved"),
        "claim_generation": int(row.get("claim_generation") or 0),
        "created_at": row.get("created_at"),
    }


class SubmissionBindingStore:
    """Exact, uniquely-indexed submission-identity bindings."""

    def __init__(self, db: Database) -> None:
        self._db = db

    async def find(self, *, principal_id: str, submission_id: str) -> dict[str, Any] | None:
        row = await self._db.fetch_one(
            "SELECT * FROM task_submission_bindings WHERE principal_id = ? AND submission_id = ?",
            (principal_id, submission_id),
        )
        return _decode(row) if row is not None else None

    async def reserve(
        self,
        *,
        principal_id: str,
        submission_id: str,
        request_digest: str,
        task_id: str,
    ) -> tuple[dict[str, Any], bool]:
        """Atomically bind the identity to the task.

        Returns ``(binding, created)``. The first commit wins: a concurrent
        submission with the same identity either adopts the original (same
        request digest) or conflicts (different digest). The UNIQUE task_id
        constraint additionally guarantees one task per binding.
        """
        now = utcnow().isoformat()
        try:
            async with self._db.transaction() as db:
                await db.execute_raw(
                    "INSERT INTO task_submission_bindings("
                    "principal_id, submission_id, request_digest, task_id, admitted, created_at, updated_at, claim_state, claim_generation"
                    ") VALUES (?, ?, ?, ?, 1, ?, ?, 'admitted', 0)",
                    (principal_id, submission_id, request_digest, task_id, now, now),
                )
        except Exception as exc:  # noqa: BLE001 - classify below
            existing = await self.find(principal_id=principal_id, submission_id=submission_id)
            if existing is not None:
                if existing["request_digest"] != request_digest:
                    raise SubmissionIdentityConflict(
                        f"submission identity {submission_id!r} for principal {principal_id!r} is already "
                        "bound to work with a different canonical request digest; identical work must "
                        "reproduce the original request exactly"
                    ) from exc
                return existing, False
            raise
        binding = {
            "principal_id": principal_id,
            "submission_id": submission_id,
            "request_digest": request_digest,
            "task_id": task_id,
            "admitted": True,
            "created_at": now,
        }
        return binding, True

    async def reserve_before_task(
        self,
        *,
        principal_id: str,
        submission_id: str,
        request_digest: str,
        task_id: str,
    ) -> tuple[dict[str, Any] | None, bool]:
        """AVI-R89-004: reserve the submission identity BEFORE task creation.

        The reservation commit is the canonical task-admission arbitrator:
        within one IMMEDIATE transaction the identity is looked up and
        inserted, so two concurrent submissions cannot both observe absence.
        Returns ``(binding, created)``:

        - ``(binding, True)``  — this caller won the identity; it holds the
          exclusive admission right (``claim_state = 'reserved'``) and may
          now create the bound task row. The task is NOT yet eligible for
          execution: enqueue happens only after the reservation is committed.
        - ``(binding, False)`` — an identical retry adopts the original task
          (``binding["task_id"]``) when it exists; the caller must NOT create
          another task and must NOT take over admission merely because a
          wait timed out (AVI-R90-004): the reservation remains owned by
          its winner until reconciliation transfers it.
        - a different digest raises :class:`SubmissionIdentityConflict` and
          no task is created.
        """
        now = utcnow().isoformat()
        try:
            async with self._db.transaction(mode="IMMEDIATE") as db:
                row = await db.fetch_one_raw(
                    "SELECT * FROM task_submission_bindings WHERE principal_id = ? AND submission_id = ?",
                    (principal_id, submission_id),
                )
                if row is not None:
                    existing = _decode(row)
                    if existing["request_digest"] != request_digest:
                        raise SubmissionIdentityConflict(
                            f"submission identity {submission_id!r} for principal {principal_id!r} is already "
                            "bound to work with a different canonical request digest; identical work must "
                            "reproduce the original request exactly"
                        )
                    return existing, False
                await db.execute_raw(
                    "INSERT INTO task_submission_bindings("
                    "principal_id, submission_id, request_digest, task_id, admitted, created_at, updated_at, claim_state, claim_generation"
                    ") VALUES (?, ?, ?, ?, 0, ?, ?, 'reserved', 0)",
                    (principal_id, submission_id, request_digest, task_id, now, now),
                )
        except SubmissionIdentityConflict:
            raise
        except Exception as exc:  # noqa: BLE001 - real reservation failure
            raise RuntimeError(
                f"submission reservation for {submission_id!r} failed; no task was created"
            ) from exc
        binding = {
            "principal_id": principal_id,
            "submission_id": submission_id,
            "request_digest": request_digest,
            "task_id": task_id,
            "admitted": False,
            "created_at": now,
        }
        return binding, True

    async def mark_admitted(self, *, principal_id: str, submission_id: str) -> None:
        """AVI-R89-004: confirm the bound task was durably created and admitted."""
        now = utcnow().isoformat()
        await self._db.execute(
            "UPDATE task_submission_bindings SET admitted = 1, claim_state = 'admitted', updated_at = ? "
            "WHERE principal_id = ? AND submission_id = ?",
            (now, principal_id, submission_id),
        )

    async def mark_reconciliation_required(self, *, principal_id: str, submission_id: str) -> None:
        """AVI-R90-005: record that the creation outcome is UNKNOWN.

        Set when the owner's admission failed AFTER the task row may have
        committed (or the existence check could not establish non-creation).
        The reservation is RETAINED: recovery adopts the bound task or
        completes the interrupted admission under the SAME task id, and a
        retry must never re-create the work.
        """
        now = utcnow().isoformat()
        await self._db.execute(
            "UPDATE task_submission_bindings SET claim_state = 'reconciliation-required', updated_at = ? "
            "WHERE principal_id = ? AND submission_id = ?",
            (now, principal_id, submission_id),
        )

    async def claim_for_reconciliation(
        self, *, principal_id: str, submission_id: str, expected_claim_generation: int
    ) -> dict[str, Any] | None:
        """AVI-R90-004: transactional compare-and-swap for takeover.

        Atomically increments ``claim_generation`` and returns the re-read
        binding ONLY when the caller observed the current generation and the
        binding still holds an unadmitted reservation
        (``admitted = 0 AND claim_state = 'reserved'``). Returns ``None``
        when the CAS loses: the caller must NOT resume admission and must
        NOT create a task — at most it may adopt an already-admitted task.

        The winner resumes the interrupted admission under the SAME
        reserved task id. No lease, heartbeat or timeout participates:
        takeover is reachable only through the explicit reconciliation
        entrypoint, never via a duplicate's wait timeout.
        """
        now = utcnow().isoformat()
        async with self._db.transaction(mode="IMMEDIATE") as db:
            cursor = await db.execute_raw(
                "UPDATE task_submission_bindings "
                "SET claim_generation = claim_generation + 1, updated_at = ? "
                "WHERE principal_id = ? AND submission_id = ? "
                "AND claim_generation = ? AND admitted = 0 AND claim_state = 'reserved'",
                (now, principal_id, submission_id, expected_claim_generation),
            )
            if cursor.rowcount != 1:
                return None
            row = await db.fetch_one_raw(
                "SELECT * FROM task_submission_bindings WHERE principal_id = ? AND submission_id = ?",
                (principal_id, submission_id),
            )
        return _decode(row) if row is not None else None

    async def rearm_after_reconciliation(
        self, *, principal_id: str, submission_id: str, expected_claim_generation: int
    ) -> dict[str, Any] | None:
        """AVI-R90-005: fenced ``reconciliation-required`` → ``reserved``.

        Recovery may resume an admission only after the UNKNOWN-creation
        marker is cleared under the same fencing contract: a transactional
        CAS on the observed ``claim_generation`` with ``admitted = 0``.
        Returns the re-read binding, or ``None`` when the CAS loses (a
        concurrent recovery caller owns the transition). The exclusive
        admission right is NOT granted here — the takeover CAS on the
        now-``reserved`` row still arbitrates who resumes.
        """
        now = utcnow().isoformat()
        async with self._db.transaction(mode="IMMEDIATE") as db:
            cursor = await db.execute_raw(
                "UPDATE task_submission_bindings SET claim_state = 'reserved', updated_at = ? "
                "WHERE principal_id = ? AND submission_id = ? "
                "AND claim_generation = ? AND admitted = 0 AND claim_state = 'reconciliation-required'",
                (now, principal_id, submission_id, expected_claim_generation),
            )
            if cursor.rowcount != 1:
                return None
            row = await db.fetch_one_raw(
                "SELECT * FROM task_submission_bindings WHERE principal_id = ? AND submission_id = ?",
                (principal_id, submission_id),
            )
        return _decode(row) if row is not None else None

    async def release(self, *, principal_id: str, submission_id: str) -> None:
        """AVI-R89-004: drop a reservation whose task was never admitted.

        Only a reservation that is NOT yet marked admitted may be released:
        an admitted binding is the record of work that EXISTS and must never
        be silently discarded by a failed redelivery.

        AVI-R90-005: a ``reconciliation-required`` reservation is likewise
        never released — its creation outcome is not provably negative, so
        releasing could let a retry create a SECOND task under the same
        client submission identity. Recovery must adopt or reconcile first.
        """
        await self._db.execute(
            "DELETE FROM task_submission_bindings "
            "WHERE principal_id = ? AND submission_id = ? AND admitted = 0 "
            "AND claim_state != 'reconciliation-required'",
            (principal_id, submission_id),
        )

    async def task_for(self, *, principal_id: str, submission_id: str, request_digest: str) -> str | None:
        """The bound task when the SAME work retries; None when unbound."""
        binding = await self.find(principal_id=principal_id, submission_id=submission_id)
        if binding is None:
            return None
        if binding["request_digest"] != request_digest:
            raise SubmissionIdentityConflict(
                f"submission identity {submission_id!r} for principal {principal_id!r} is already "
                "bound to work with a different canonical request digest"
            )
        return binding["task_id"]
