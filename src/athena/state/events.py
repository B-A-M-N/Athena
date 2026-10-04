from __future__ import annotations

import asyncio
import json
import hashlib
import inspect
import logging
from datetime import datetime
from dataclasses import dataclass, replace
from typing import Any, Mapping

from aiosqlite import IntegrityError

from athena.protocol.events import Event, make_event
from athena.state.database import Database

_logger = logging.getLogger("athena.events")


class EventIdConflictError(RuntimeError):
    """A stable event id already exists durably after deduplication failed."""


class EventSequenceConflictError(RuntimeError):
    """Residual sequence collision survived the bounded IMMEDIATE retry bound.

    Callers must surface this as recovery-required rather than retry forever.
    """


FAST_EVENT_TYPES = frozenset(
    {
        "ModelDelta",
        "ModelReasoningDelta",
        "StdoutChunk",
        "StderrChunk",
        "CapabilityProgress",
    }
)


EVENT_IDENTITY_VERSION = 2


def _canonical_identity(event: Event) -> dict[str, Any]:
    """Return implementation-independent event identity.

    ``timestamp`` and ``sequence`` are intentionally excluded: the former is
    transport/replay metadata and the latter is assigned by the durable log.
    """
    return {
        "version": EVENT_IDENTITY_VERSION,
        "schema_version": event.schema_version,
        "type": event.type,
        "task_id": event.task_id,
        "session_id": event.session_id,
        "causal_id": event.causal_id,
        "session_message_watermark": event.session_message_watermark,
        "payload": dict(event.payload or {}),
    }


def _identity_hash(event: Event) -> str:
    encoded = json.dumps(
        _canonical_identity(event), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def _identity_json(event: Event) -> str:
    return json.dumps(_canonical_identity(event), sort_keys=True, separators=(",", ":"))


def _validate_batch_identities(events: tuple[Event, ...] | list[Event]) -> None:
    """Reject reuse of one stable ID for different identities inside a batch."""
    by_id: dict[str, tuple[dict[str, Any], str]] = {}
    for event in events:
        if not event.id:
            continue
        identity = _canonical_identity(event)
        digest = _identity_hash(event)
        existing = by_id.get(event.id)
        if existing is None:
            by_id[event.id] = (identity, digest)
        elif existing[1] != digest:
            raise EventIdConflictError(
                f"duplicate event id {event.id!r} carries conflicting event identity"
            )


@dataclass
class _Subscription:
    callback: Any
    event_types: frozenset[str] | None = None
    excluded_types: frozenset[str] = frozenset()
    queue: asyncio.Queue | None = None
    worker: asyncio.Task | None = None

    def accepts(self, event_type: str) -> bool:
        return event_type not in self.excluded_types and (
            self.event_types is None or event_type in self.event_types
        )


class EventStore:
    """Append-only, idempotent event log (BUILDSPEC sections 78-83).

    Events are immutable. ``append_event`` is the SINGLE authoritative append
    path (P0-20): it assigns the per-task ``sequence`` atomically from the
    database (``SELECT COALESCE(MAX(sequence), 0) + 1``) inside a transaction, so the
    ``UNIQUE(task_id, sequence)`` constraint can never collide and no event is
    silently dropped — regardless of how many emitters write for the same task
    or across process restarts. No component may manufacture its own sequence.

    Consumers tolerate duplicate delivery, so re-driven events deduplicate by
    stable event id on append (section 81).
    """

    _COLS = (
        "id, task_id, session_id, type, sequence, timestamp, schema_version, payload, "
        "causal_id, session_message_watermark, identity_version, identity_hash, identity_fields"
    )

    def __init__(self, db: Database) -> None:
        self._db = db
        self._subscribers: list[_Subscription] = []
        self._append_condition = asyncio.Condition()
        self._append_generation = 0
        self._append_guard = asyncio.Lock()
        self._fast_pending: list[Event] = []
        self._fast_flush_task: asyncio.Task | None = None
        self._fast_batch_size = 128
        self._fast_flush_delay = 0.02

    def subscribe(
        self,
        callback: Any,
        *,
        event_types: set[str] | frozenset[str] | tuple[str, ...] | None = None,
        exclude_event_types: set[str] | frozenset[str] | tuple[str, ...] = (),
    ) -> None:
        """Register an event observer after durable append succeeds.

        Stream events are delivered through a bounded, coalescing queue so a
        slow projection cannot backpressure provider output. Control/evidence
        events retain the awaited subscriber semantics used by durable
        projections. ``event_types`` and ``exclude_event_types`` keep broad
        observers from receiving noise they cannot act on.
        """
        selected = None if event_types is None else frozenset(map(str, event_types))
        excluded = frozenset(map(str, exclude_event_types))
        for subscription in self._subscribers:
            if subscription.callback == callback:
                subscription.event_types = selected
                subscription.excluded_types = excluded
                return
        self._subscribers.append(
            _Subscription(
                callback=callback,
                event_types=selected,
                excluded_types=excluded,
            )
        )

    def unsubscribe(self, callback: Any) -> None:
        """Remove an event observer without affecting the event log."""
        remaining: list[_Subscription] = []
        for subscription in self._subscribers:
            if subscription.callback == callback:
                if subscription.worker is not None:
                    subscription.worker.cancel()
                continue
            remaining.append(subscription)
        self._subscribers = remaining

    @property
    def append_generation(self) -> int:
        """Return a process-local generation for same-process live streams."""
        return self._append_generation

    async def wait_for_append(self, after_generation: int) -> int:
        """Wake when a same-process append occurs.

        Callers still use a bounded timeout around this method because another
        Athena process may append to the same database without sharing this
        in-process condition.
        """
        async with self._append_condition:
            while self._append_generation <= after_generation:
                await self._append_condition.wait()
            return self._append_generation

    async def append_event(
        self,
        type_: str,
        payload: Mapping[str, Any] | None = None,
        *,
        task_id: str | None = None,
        session_id: str | None = None,
        causal_id: str | None = None,
        id: str | None = None,
        session_message_watermark: int | None = None,
    ) -> Event:
        event = make_event(
            type=type_,
            payload=payload,
            task_id=task_id,
            session_id=session_id,
            id=id,
            causal_id=causal_id,
            session_message_watermark=int(session_message_watermark or 0),
        )
        if type_ in FAST_EVENT_TYPES:
            return await self._buffer_fast(event)
        return await self._append_durable(event)

    async def _append_durable(self, event: Event) -> Event:
        """Append control/evidence events after flushing prior stream data.

        Stable-ID idempotency can drop every member of the batch after a
        process restart. Return the canonical durable event for that case so
        a re-driven terminal transition is idempotent instead of failing on
        an empty result.
        """
        async with self._append_guard:
            pending = self._take_fast_locked(task_id=event.task_id)
            durable = await self._write_batch((*pending, event))
        if not durable:
            return event
        await self._publish(durable)
        return durable[-1]

    async def _buffer_fast(self, event: Event) -> Event:
        """Queue presentation traffic without putting SQLite on its hot path."""
        async with self._append_guard:
            self._fast_pending.append(event)
            if len(self._fast_pending) >= self._fast_batch_size:
                self._schedule_fast_flush_locked(delay=0)
            elif self._fast_flush_task is None or self._fast_flush_task.done():
                self._schedule_fast_flush_locked(delay=self._fast_flush_delay)
        # Sequence is assigned only when the batch is durably committed.  A
        # caller needing replay identity must flush or query the store first.
        return event

    def _schedule_fast_flush_locked(self, *, delay: float) -> None:
        async def flush_later() -> None:
            if delay:
                await asyncio.sleep(delay)
            try:
                await self.flush_fast_events()
            except asyncio.CancelledError:
                raise
            except Exception:  # rationale: background flush must not kill producer tasks
                _logger.exception("buffered event flush failed")
            finally:
                # A producer can enqueue between _take_fast_locked() and the
                # end of the write.  Keep that tail from waiting forever for
                # an unrelated control event.
                async with self._append_guard:
                    if self._fast_pending and self._fast_flush_task is asyncio.current_task():
                        self._schedule_fast_flush_locked(delay=self._fast_flush_delay)

        self._fast_flush_task = asyncio.create_task(flush_later())

    def _take_fast_locked(self, *, task_id: str | None) -> list[Event]:
        if task_id is None:
            pending = self._fast_pending
            self._fast_pending = []
            return pending
        selected = [event for event in self._fast_pending if event.task_id == task_id]
        self._fast_pending = [event for event in self._fast_pending if event.task_id != task_id]
        return selected

    async def flush_fast_events(self, task_id: str | None = None) -> None:
        """Durably flush queued stream events before a caller's final event.

        ``task_id=None`` flushes all pending stream traffic.  A task-scoped
        flush is used by control events so unrelated model streams do not
        block one another.
        """
        async with self._append_guard:
            pending = self._take_fast_locked(task_id=task_id)
            if not pending:
                return
            durable = await self._write_batch(tuple(pending))
        await self._publish(durable)

    async def _write_batch(self, events: tuple[Event, ...]) -> list[Event]:
        if not events:
            return []

        # Stable-ID idempotency (contract section 81) applies to every event,
        # including fast events whose append() path skips the precheck. Drop
        # duplicates against durable rows and within the incoming batch BEFORE
        # sequence allocation so a duplicate never consumes a sequence or
        # enters the sequence-collision retry loop. Dedup queries run inside
        # the transaction to keep them serialized with the write itself.
        unique: list[Event] = []
        seen_ids: set[str] = set()
        for event in events:
            if not event.id:
                unique.append(event)
            elif event.id not in seen_ids:
                seen_ids.add(event.id)
                unique.append(event)
        _validate_batch_identities(events)

        # The IMMEDIATE transaction owns sequence allocation for the task.
        # A DEFERRED transaction would let two writers both read the same
        # MAX(sequence) before either commits, then retry on UNIQUE collision.
        # IMMEDIATE serializes writers at BEGIN so the first writer commits
        # cleanly and a residual retry only handles a rare same-task race.
        retries = 0
        max_retries = 8
        while True:
            try:
                async with self._db.transaction(mode="IMMEDIATE") as db:
                    if seen_ids:
                        placeholders = ",".join("?" for _ in seen_ids)
                        rows = await db.fetch_all_raw(
                            f"SELECT id, identity_hash FROM events WHERE id IN ({placeholders})",
                            list(seen_ids),
                        )
                        existing = {
                            str(row["id"]): (row.get("identity_hash") or "").strip() for row in rows
                        }
                        checked: list[Event] = []
                        for event in unique:
                            stored_hash = existing.get(event.id or "")
                            if stored_hash is None:
                                checked.append(event)
                                continue
                            if stored_hash != _identity_hash(event):
                                raise EventIdConflictError(
                                    f"conflicting event identity for stable id {event.id!r}"
                                )
                        unique = checked
                    if not unique:
                        return []

                    pending = unique
                    next_sequences: dict[str | None, int] = {}
                    durable: list[Event] = []
                    for item in pending:
                        if item.session_id and item.session_message_watermark == 0:
                            boundary = await db.fetch_one_raw(
                                "SELECT COALESCE(MAX(session_ordinal), 0) AS ordinal "
                                "FROM messages WHERE session_id = ?",
                                (item.session_id,),
                            )
                            item = replace(
                                item,
                                session_message_watermark=int((boundary or {}).get("ordinal") or 0),
                            )
                        if item.task_id not in next_sequences:
                            row = await db.fetch_one_raw(
                                "SELECT COALESCE(MAX(sequence), 0) + 1 AS seq "
                                "FROM events WHERE task_id = ?",
                                (item.task_id,),
                            )
                            next_sequences[item.task_id] = (
                                int(row["seq"]) if row and row.get("seq") else 1
                            )
                        committed = replace(
                            item,
                            sequence=next_sequences[item.task_id],
                        )
                        durable.append(committed)
                        next_sequences[item.task_id] += 1
                    await db.executemany_raw(
                        f"INSERT INTO events({self._COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        [self._values(event) for event in durable],
                    )
                return durable
            except IntegrityError as exc:
                # Retry only a genuine concurrent (task_id, sequence) UNIQUE
                # collision. An events.id conflict means the stable-ID
                # duplicate raced this batch: re-read the existing row and
                # treat identical redelivery as idempotent success. Conflicting
                # reuse of the same ID is a real contract violation.
                message = str(exc)
                if "events.task_id, events.sequence" not in message:
                    if "events.id" in message:
                        conflicting = [
                            e for e in unique if e.id and await self._is_identical_event(e)
                        ]
                        if len(conflicting) == len([e for e in unique if e.id]):
                            # Every conflicting ID is an identical redelivery.
                            return []
                        raise EventIdConflictError(
                            "conflicting stable event id reuse rejected by database"
                        ) from exc
                    raise
                retries += 1
                if retries >= max_retries:
                    raise EventSequenceConflictError(
                        f"event sequence allocation conflicted {retries} times "
                        f"for task {item.task_id!r}"
                    ) from exc
                continue

    async def _is_identical_event(self, event: Event) -> bool:
        """Return whether the durable row for this event ID matches the payload."""
        row = await self._db.fetch_one(
            "SELECT type, task_id, session_id, payload, causal_id FROM events WHERE id = ?",
            (event.id,),
        )
        if row is None:
            return False
        try:
            stored_payload = json.loads(row["payload"] or "{}")
        except (TypeError, ValueError):
            stored_payload = {}
        return (
            str(row["type"] or "") == event.type
            and str(row["task_id"] or "") == str(event.task_id or "")
            and str(row["session_id"] or "") == str(event.session_id or "")
            and str(row["causal_id"] or "") == str(event.causal_id or "")
            and stored_payload == dict(event.payload)
        )

    async def close(self) -> None:
        """Flush presentation traffic and stop all owned tasks.

        Cancellation of subscriber workers is the EventStore's responsibility
        (P1): ``unsubscribe()`` cannot await, so ``close()`` must gather every
        still-running drain task to prevent orphaned ``queue.get()`` tasks.
        """
        await self.flush_fast_events()
        task = self._fast_flush_task
        if task is not None and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self._fast_flush_task = None

        workers = [
            subscription.worker
            for subscription in self._subscribers
            if subscription.worker is not None and not subscription.worker.done()
        ]
        for worker in workers:
            worker.cancel()
        if workers:
            await asyncio.gather(*workers, return_exceptions=True)
        self._subscribers.clear()

    async def _publish(self, events: list[Event]) -> None:
        if not events:
            return
        await self._notify_append()
        for event in events:
            for callback in tuple(self._subscribers):
                if callback.accepts(event.type):
                    if event.type in FAST_EVENT_TYPES:
                        self._enqueue_fast(callback, event)
                    else:
                        await self._deliver(callback, event)

    async def append(self, event: Event) -> None:
        if event.type not in FAST_EVENT_TYPES:
            if event.id and await self._db.fetch_one(
                "SELECT id FROM events WHERE id = ?", (event.id,)
            ):
                return
        await self.append_event(
            event.type,
            event.payload,
            task_id=event.task_id,
            session_id=event.session_id,
            causal_id=event.causal_id,
            id=event.id,
        )

    async def _notify_append(self) -> None:
        async with self._append_condition:
            self._append_generation += 1
            self._append_condition.notify_all()

    async def _deliver(self, subscription: _Subscription, event: Event) -> None:
        try:
            outcome = subscription.callback(event)
            if inspect.isawaitable(outcome):
                await outcome
        except Exception:  # rationale: isolate broken projection from durable write
            _logger.warning(
                "event subscriber failed for %s",
                event.type,
                exc_info=True,
            )

    def _enqueue_fast(self, subscription: _Subscription, event: Event) -> None:
        if subscription.queue is None:
            subscription.queue = asyncio.Queue(maxsize=64)
        queue = subscription.queue
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            pending: list[Event] = []
            while True:
                try:
                    pending.append(queue.get_nowait())
                except asyncio.QueueEmpty:
                    break
            pending.append(event)
            pending = _coalesce_fast_events(pending)
            for item in pending[-queue.maxsize :]:
                queue.put_nowait(item)
        if subscription.worker is None or subscription.worker.done():
            subscription.worker = asyncio.create_task(self._drain_fast(subscription))

    async def _drain_fast(self, subscription: _Subscription) -> None:
        queue = subscription.queue
        if queue is None:
            return
        while True:
            event = await queue.get()
            try:
                await self._deliver(subscription, event)
            finally:
                queue.task_done()

    @staticmethod
    def _values(event: Event) -> tuple:
        return (
            event.id,
            event.task_id,
            event.session_id,
            event.type,
            event.sequence,
            event.timestamp.isoformat(),
            event.schema_version,
            json.dumps(dict(event.payload)),
            event.causal_id,
            event.session_message_watermark,
            EVENT_IDENTITY_VERSION,
            _identity_hash(event),
            _identity_json(event),
        )

    async def list_for_task(
        self,
        task_id: str,
        after_sequence: int = 0,
    ) -> list[Event]:
        await self.flush_fast_events(task_id)
        rows = await self._db.fetch_all(
            "SELECT * FROM events WHERE task_id = ? AND sequence > ? ORDER BY sequence ASC",
            (task_id, after_sequence),
        )
        return [_row_to_event(r) for r in rows]

    async def list_trigger_observations(self, task_id: str, *, limit: int = 20) -> list[Event]:
        """Return the most recent events carrying a trigger observation for a task."""
        await self.flush_fast_events(task_id)
        rows = await self._db.fetch_all(
            "SELECT * FROM events WHERE task_id = ? AND payload LIKE '%trigger_event%'"
            " ORDER BY sequence DESC LIMIT ?",
            (task_id, int(limit)),
        )
        return [_row_to_event(r) for r in reversed(rows)]

    async def list_recent(
        self,
        *,
        after_rowid: int = 0,
        limit: int = 200,
    ) -> list[Event]:
        """Global tail across all tasks, ordered by insertion (rowid).

        ``after_rowid`` is the last rowid seen by the caller (the viewer's
        cursor); only newer events are returned. Distinct from per-task
        ``sequence``, which resets per task.
        """
        await self.flush_fast_events()
        rows = await self._db.fetch_all(
            "SELECT *, rowid AS _rid FROM events WHERE rowid > ? ORDER BY rowid ASC LIMIT ?",
            (after_rowid, int(limit)),
        )
        out = []
        for r in rows:
            ev = _row_to_event(r)
            try:
                rid = int(r.get("_rid") or 0)
            except (TypeError, ValueError):
                rid = after_rowid
            object.__setattr__(ev, "_rowid", rid)  # frozen dataclass
            out.append(ev)
        return out

    async def list_for_session(self, session_id: str) -> list[Event]:
        await self.flush_fast_events()
        rows = await self._db.fetch_all(
            "SELECT * FROM events WHERE session_id = ? ORDER BY timestamp ASC, sequence ASC",
            (session_id,),
        )
        return [_row_to_event(r) for r in rows]

    async def latest_for_session(
        self,
        session_id: str,
        event_type: str,
    ) -> Event | None:
        """Return one session event without materializing its history."""
        await self.flush_fast_events()
        row = await self._db.fetch_one(
            "SELECT * FROM events WHERE session_id = ? AND type = ? ORDER BY rowid DESC LIMIT 1",
            (session_id, event_type),
        )
        return _row_to_event(row) if row is not None else None

    async def last_sequence(self, task_id: str) -> int:
        await self.flush_fast_events(task_id)
        row = await self._db.fetch_one(
            "SELECT MAX(sequence) AS seq FROM events WHERE task_id = ?",
            (task_id,),
        )
        return int((row or {}).get("seq") or 0)


def _row_to_event(row: dict | Any) -> Event:
    payload = json.loads(row["payload"]) if row.get("payload") else {}
    return Event(
        id=row["id"],
        type=row["type"],
        sequence=row["sequence"],
        timestamp=datetime.fromisoformat(row["timestamp"]),
        task_id=row.get("task_id"),
        session_id=row.get("session_id"),
        schema_version=row.get("schema_version", 1),
        payload=payload,
        causal_id=row.get("causal_id"),
        session_message_watermark=int(row.get("session_message_watermark") or 0),
    )


def _coalesce_fast_events(events: list[Event]) -> list[Event]:
    """Coalesce adjacent presentation chunks while retaining control order."""
    output: list[Event] = []
    keys = {
        "ModelDelta": "text",
        "StdoutChunk": "data",
        "StderrChunk": "data",
    }
    for event in events:
        if output:
            previous = output[-1]
            key = keys.get(event.type)
            if (
                key is not None
                and previous.type == event.type
                and previous.task_id == event.task_id
                and previous.session_id == event.session_id
            ):
                payload = dict(previous.payload)
                payload[key] = str(payload.get(key) or "") + str(event.payload.get(key) or "")
                output[-1] = replace(event, payload=payload)
                continue
        output.append(event)
    return output


__all__ = [
    "EventIdConflictError",
    "EventSequenceConflictError",
    "EventStore",
    "FAST_EVENT_TYPES",
]
