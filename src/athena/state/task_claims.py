"""Task claim, lease, and ownership acquisition mechanics.

Split from :mod:`athena.state.tasks` at the ownership boundary: the store
owns durable rows; this module owns the atomic claim/lease/acquire
operations that protect against duplicate execution.
"""

from __future__ import annotations

from datetime import timedelta

from athena.protocol.errors import IllegalStateTransition, TaskOwnershipLost
from athena.protocol.messages import utcnow
from athena.protocol.tasks import TaskStatus
from athena.state.task_row_codec import decode_task_row, parse_iso


class TaskClaimMixin:
    """Lease/claim/acquire methods mixed into TaskStore.

    Kept as a mixin rather than a separate class so TaskStore remains the
    single public type; the methods use ``self._db`` directly.
    """

    async def claim_next(self, target_statuses: tuple[TaskStatus, ...]) -> dict | None:
        """Atomically claim one schedulable task.

        SQLite has no SELECT ... FOR UPDATE; correctness comes from doing the
        read + compare-and-set status update inside a single transaction.
        """
        if not target_statuses:
            return None
        vals = [s.value for s in target_statuses]
        placeholders = ",".join("?" for _ in target_statuses)
        async with self._db.transaction():
            row = await self._db.fetch_one_raw(
                f"SELECT id, status FROM tasks "
                f"WHERE status IN ({placeholders}) "
                f"ORDER BY created_at ASC LIMIT 1",
                vals,
            )
            if row is None:
                return None
            task_id = row["id"]
            current = TaskStatus(row["status"])
            running = TaskStatus.RUNNING
            if running not in current.legal_transitions():
                return None
            now = utcnow().isoformat()
            await self._db.execute_raw(
                "UPDATE tasks SET status = ?, updated_at = ?, started_at = ? WHERE id = ?",
                (running.value, now, now, task_id),
            )
            claimed = await self._db.fetch_one_raw("SELECT * FROM tasks WHERE id = ?", (task_id,))
            return decode_task_row(claimed) if claimed else None

    async def claim_with_lease(
        self,
        target_statuses: tuple[TaskStatus, ...],
        *,
        worker_id: str,
        lease_duration_seconds: float = 300.0,
        reclaim_grace_seconds: float = 0.0,
    ) -> dict | None:
        """Atomically claim a task with a worker-specific lease.

        Transitions QUEUED|INTERRUPTED -> RUNNING. If a task is already RUNNING
        but its lease has expired by more than ``reclaim_grace_seconds``, it can
        be re-claimed by the new worker via lease transfer (CAS on
        claimed_by/lease_expires_at). The grace exists so a live owner whose
        heartbeat tick was merely delayed by a loaded event loop keeps
        ownership: callers should set the grace near their renewal interval so
        reclaim requires the owner to have missed substantially more than one
        tick — a genuinely dead process, not scheduler jitter.
        """
        if not target_statuses:
            return None
        vals = [s.value for s in target_statuses]
        placeholders = ",".join("?" for _ in target_statuses)
        now = utcnow()
        now_iso = now.isoformat()
        reclaim_deadline = (now - timedelta(seconds=max(reclaim_grace_seconds, 0.0))).isoformat()
        async with self._db.transaction():
            # Look for a schedulable task: QUEUED/INTERRUPTED first, then
            # RUNNING with expired lease (reclaim abandoned work).
            row = await self._db.fetch_one_raw(
                f"SELECT id, status, claimed_by, lease_expires_at FROM tasks "
                f"WHERE status IN ({placeholders}) "
                f"ORDER BY created_at ASC LIMIT 1",
                vals,
            )
            if row is None:
                # No QUEUED/INTERRUPTED; try to reclaim an expired lease
                row = await self._db.fetch_one_raw(
                    "SELECT id, status, claimed_by, lease_expires_at FROM tasks "
                    "WHERE status = 'RUNNING' AND lease_expires_at IS NOT NULL "
                    "AND lease_expires_at < ? "
                    "ORDER BY created_at ASC LIMIT 1",
                    (reclaim_deadline,),
                )
            if row is None:
                return None
            task_id = row["id"]
            current = TaskStatus(row["status"])
            lease_expires = now + timedelta(seconds=lease_duration_seconds)
            # CAS update: only succeeds if state hasn't changed under us
            if current == TaskStatus.RUNNING:
                # Reclaiming expired lease — CAS on claimed_by/lease_expires_at
                cas_where = "id = ? AND status = 'RUNNING' AND lease_expires_at < ?"
                cas_params: tuple = (task_id, reclaim_deadline)
            else:
                cas_where = "id = ? AND status = ?"
                cas_params = (task_id, current.value)
            cursor = await self._db.execute_raw(
                f"UPDATE tasks SET status = 'RUNNING', updated_at = ?, "
                f"started_at = COALESCE(started_at, ?), "
                f"claimed_by = ?, claim_started_at = ?, lease_expires_at = ?, "
                f"claim_generation = COALESCE(claim_generation, 0) + 1 "
                f"WHERE {cas_where}",
                (now_iso, now_iso, worker_id, now_iso, lease_expires.isoformat(), *cas_params),
            )
            if cursor.rowcount != 1:
                # The row changed under us between SELECT and UPDATE; the CAS
                # must not silently return a task this worker does not own.
                return None
            claimed = await self._db.fetch_one_raw("SELECT * FROM tasks WHERE id = ?", (task_id,))
            return decode_task_row(claimed) if claimed else None

    async def renew_lease(
        self,
        task_id: str,
        *,
        worker_id: str,
        lease_duration_seconds: float = 300.0,
    ) -> bool:
        """Extend a RUNNING task's lease, CAS on the owning worker.

        Also re-adopts an unowned RUNNING task whose lease window has passed
        (``claimed_by IS NULL`` with no fresh lease — the state a task is in
        right after a WAITING_* → RUNNING resume, where the lease was
        deliberately cleared on park). Adoption is itself a CAS: two
        concurrent renewers cannot both win, and adoption never races a
        legitimately-parked task whose resume slot another worker may hold.

        Returns ``True`` only when the update affected exactly one row this
        worker owns (or just adopted) while the task is still RUNNING. A
        ``False`` return means either the task is not RUNNING, or ownership
        was lost to another worker; the caller must stop driving the task
        unless it verifies the task is parked/paused.
        """
        now = utcnow()
        new_expiry = (now + timedelta(seconds=lease_duration_seconds)).isoformat()
        cursor = await self._db.execute(
            "UPDATE tasks SET lease_expires_at = ?, updated_at = ?, "
            "claimed_by = ?, claim_started_at = COALESCE(claim_started_at, ?) "
            "WHERE id = ? AND status = 'RUNNING' "
            "AND (claimed_by = ? OR (claimed_by IS NULL AND (lease_expires_at IS NULL "
            "OR lease_expires_at < ?)))",
            (
                new_expiry,
                now.isoformat(),
                worker_id,
                now.isoformat(),
                task_id,
                worker_id,
                now.isoformat(),
            ),
        )
        return cursor.rowcount == 1

    async def acquire_with_ownership(
        self,
        task_id: str,
        *,
        worker_id: str,
        lease_duration_seconds: float = 300.0,
    ) -> dict | None:
        """Acquire a specific task with worker ownership.

        Only succeeds if the task is in QUEUED or INTERRUPTED status. If the task
        is already RUNNING under a different worker (with a non-expired lease),
        raises IllegalStateTransition. If RUNNING under this same worker, allows
        re-acquire (idempotent). If RUNNING with an expired lease, allows
        re-acquire by the new worker.
        """
        now = utcnow()
        now_iso = now.isoformat()
        async with self._db.transaction():
            row = await self._db.fetch_one_raw(
                "SELECT status, claimed_by, lease_expires_at FROM tasks WHERE id = ?",
                (task_id,),
            )
            if row is None:
                return None
            current = TaskStatus(row["status"])
            running = TaskStatus.RUNNING
            if current in (TaskStatus.QUEUED, TaskStatus.INTERRUPTED):
                if running not in current.legal_transitions():
                    return None
            elif current == running:
                lease_expires = row.get("lease_expires_at")
                expires = parse_iso(lease_expires) if lease_expires else None
                owned_by_other = (
                    row.get("claimed_by") is not None and row.get("claimed_by") != worker_id
                )
                if expires is not None and expires <= now:
                    pass  # lease expired: allow re-acquire by new worker
                elif owned_by_other:
                    raise IllegalStateTransition(
                        f"task {task_id} already claimed by worker {row.get('claimed_by')!r}"
                    )
            else:
                return None
            lease_expires = now + timedelta(seconds=lease_duration_seconds)
            cursor = await self._db.execute_raw(
                "UPDATE tasks SET status = ?, updated_at = ?, "
                "started_at = COALESCE(started_at, ?), "
                "claimed_by = ?, claim_started_at = ?, lease_expires_at = ? "
                "WHERE id = ? AND status = ?",
                (
                    running.value,
                    now_iso,
                    now_iso,
                    worker_id,
                    now_iso,
                    lease_expires.isoformat(),
                    task_id,
                    current.value,
                ),
            )
            if cursor.rowcount != 1:
                # CAS lost: the row changed between SELECT and UPDATE. That is
                # an ownership boundary, not an empty result — surface it so a
                # targeted runner cannot execute a task it does not own.
                raise TaskOwnershipLost(
                    f"task {task_id} changed state during acquisition "
                    f"(CAS lost for worker {worker_id!r})"
                )
            claimed = await self._db.fetch_one_raw("SELECT * FROM tasks WHERE id = ?", (task_id,))
            return decode_task_row(claimed) if claimed else None
