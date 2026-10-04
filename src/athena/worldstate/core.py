"""World state: claims, evidence, invariants, and structured task reality.

Three cooperating pieces of the fusion thesis:

1. ClaimRegistry  — every assertion ("all tests pass") is bound to the
   evidence that proved it (execution id, command, exit code, revision).
   When the workspace changes afterward, affected claims become STALE:
   not false, but no longer trustworthy without reverification.

2. InvariantSet   — invariants checked ONCE per speculative experiment,
   after shadow execution and BEFORE commit (P1-22: this is a pre-commit
   gate, not a per-mutation runtime envelope — the fusion orchestrator
   is its only evaluator).

3. TaskWorldState — a structured, execution-grounded snapshot of what is
   actually true for a task right now: dirty files, mutation counts,
   session liveness, verified/contradicted claims. The model perceives
   maintained machine state instead of re-reading noisy logs.

All three read and write canonical durable stores; none execute anything.
"""

from __future__ import annotations

import asyncio
import logging
import os
from typing import TYPE_CHECKING, Any

from athena.concurrency import run_blocking
from athena.protocol.ids import new_id
from athena.worldstate.durable_claims import DurableClaimMixin
from athena.worldstate.invariants import InvariantSet
from dataclasses import dataclass

from athena.worldstate.dependencies import (
    Claim,
    ClaimStatus,
    DependencyChange,
    DependencyKind,
    DependencyRef,
    dependency_matches,
)


if TYPE_CHECKING:  # pragma: no cover
    from athena.worldstate.store import WorldStateStore


@dataclass(frozen=True)
class WorldStatePorts:
    """Explicit dependencies for TaskWorldState — no service object."""

    world_state_store: WorldStateStore | None = None
    runtime_session_store: Any | None = None
    event_store: Any | None = None
    mutation_store: Any | None = None


__all__ = [
    "ClaimRegistry",
    "DependencyChange",
    "DurableClaimRegistry",
    "InvariantSet",
    "TaskWorldState",
    "WorldStatePorts",
]

_logger = logging.getLogger("athena.worldstate")


class ClaimRegistry(DurableClaimMixin):
    """Claims bound to evidence, invalidated by later mutations.

    With ``store=None`` (default) the registry is purely in-memory exactly as
    before. With a ``WorldStateStore``, every record/flip is also persisted
    (best-effort background writes; call :meth:`flush` to await them).
    """

    def __init__(
        self,
        *,
        store: WorldStateStore | None = None,
        scope_task_id: str | None = None,
    ) -> None:
        self._claims: dict[str, Claim] = {}
        self._store = store
        self._scope_task_id = scope_task_id
        self._pending: set[asyncio.Task] = set()

    # -- persistence helpers -------------------------------------------------

    def _persist(self, coro) -> None:
        """Schedule a durable write without blocking the sync API."""
        if self._store is None:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return  # no running loop: in-memory only (matches legacy behavior)
        task = loop.create_task(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def flush(self) -> None:
        """Await any outstanding persistence writes."""
        if self._pending:
            await asyncio.gather(*list(self._pending))

    def record(
        self,
        *,
        text: str,
        evidence: dict,
        task_id: str | None = None,
        depends_on: tuple[DependencyRef, ...] = (),
        depends_on_paths: tuple[str, ...] = (),
    ) -> Claim:
        """Record a claim with typed dependency refs.

        ``depends_on_paths`` is a compatibility decoder converted immediately
        into typed workspace-path refs; new callers should use ``depends_on``.
        """
        refs = tuple(depends_on or ())
        for path in depends_on_paths or ():
            refs = (*refs, DependencyRef.workspace_path(str(path)))
        if self._store is not None:
            raise RuntimeError("durable ClaimRegistry requires record_durable()")
        claim = Claim(
            id=new_id("claim"),
            task_id=task_id,
            text=text,
            status=ClaimStatus.VERIFIED,
            evidence=dict(evidence),
            depends_on=refs,
        )
        self._claims[claim.id] = claim
        return claim

    def get(self, claim_id: str) -> Claim | None:
        return self._claims.get(claim_id)

    def for_task(self, task_id: str | None) -> list[Claim]:
        return [c for c in self._claims.values() if c.task_id == task_id]

    async def load_from_store(self, task_id: str | None = None) -> int:
        """Hydrate in-memory claims from the durable store (restart path)."""
        from athena.worldstate.store import WorldStateStore

        if not isinstance(self._store, WorldStateStore):
            return 0
        await self.flush()
        records = await self._store.claims_for_task(task_id)
        for rec in records:
            raw_refs = rec.get("depends_on") or ()
            refs = tuple(
                DependencyRef.from_record(dict(ref))
                if isinstance(ref, dict)
                else DependencyRef.workspace_path(str(ref))
                for ref in raw_refs
                if ref
            )
            if not refs:
                refs = tuple(
                    DependencyRef.workspace_path(str(path))
                    for path in (rec.get("depends_on_paths") or ())
                )
            claim = Claim(
                id=rec["id"],
                task_id=rec.get("task_id"),
                text=rec.get("text") or "",
                status=rec.get("status") or ClaimStatus.VERIFIED,
                evidence=rec.get("evidence") or {},
                depends_on=refs,
                invalidated_by=list(rec.get("invalidated_by") or []),
            )
            self._claims[claim.id] = claim
        return len(records)

    def invalidate_dependencies(
        self,
        changes: list[DependencyChange],
        *,
        mutation_id: str | None = None,
        mutation_sequence: int | None = None,
        mutation_event_sequence: int | None = None,
    ) -> list[Claim]:
        """Mark claims STALE when a typed dependency they cite has changed.

        This is the typed invalidation authority (item 5). Path mutation is
        one resolver among the eight dependency kinds; artifact revision,
        capability-result, external-receipt, research-evidence, workflow-run,
        environment-fingerprint, and database-resource changes all use the
        same boundary.
        """
        if self._store is not None:
            raise RuntimeError("durable ClaimRegistry requires invalidate_dependencies_durable()")
        flipped: list[Claim] = []
        for claim in self._claims.values():
            if claim.status != ClaimStatus.VERIFIED:
                continue
            # A claim with no typed dependencies is unscoped: it depends on
            # the whole workspace, so any observed change makes it stale.
            has_typed = bool(claim.depends_on)
            path_changes = [c for c in changes if c.kind == DependencyKind.WORKSPACE_PATH]
            if not has_typed and path_changes:
                matched = True
            else:
                matched = any(
                    dependency_matches(ref, change)
                    for ref in claim.depends_on
                    for change in changes
                )
            if not matched:
                continue
            claim.status = ClaimStatus.STALE
            path_refs = sorted(
                {c.reference for c in changes if c.kind == DependencyKind.WORKSPACE_PATH}
            )
            reason: dict[str, Any] = {
                "dependencies": [
                    {
                        "kind": c.kind.value if hasattr(c.kind, "value") else str(c.kind),
                        "reference": c.reference,
                    }
                    for c in changes
                ],
            }
            if path_refs:
                reason["paths"] = path_refs
            if mutation_id is not None:
                reason["mutation_id"] = mutation_id
            if mutation_sequence is not None:
                reason["mutation_sequence"] = mutation_sequence
            if mutation_event_sequence is not None:
                reason["mutation_event_sequence"] = mutation_event_sequence
            claim.invalidated_by.append(reason)
            flipped.append(claim)
            _logger.info("claim %s STALE (%s)", claim.id, claim.text[:60])
        return flipped

    def invalidate_for_paths(
        self,
        changed_paths: list[str],
        *,
        mutation_id: str | None = None,
        mutation_sequence: int | None = None,
        mutation_event_sequence: int | None = None,
    ) -> list[Claim]:
        """Path convenience wrapper constructing DependencyChange objects."""
        changes = [DependencyChange(DependencyKind.WORKSPACE_PATH, str(p)) for p in changed_paths]
        return self.invalidate_dependencies(
            changes,
            mutation_id=mutation_id,
            mutation_sequence=mutation_sequence,
            mutation_event_sequence=mutation_event_sequence,
        )

    def contradict(self, claim_id: str, because: str) -> Claim | None:
        claim = self._claims.get(claim_id)
        if claim is None:
            return None
        if self._store is not None:
            raise RuntimeError("durable ClaimRegistry requires contradict_durable()")
        claim.status = ClaimStatus.CONTRADICTED
        claim.invalidated_by.append({"because": because})
        return claim


# ---------------------------------------------------------------------------
# Structured task world state
# ---------------------------------------------------------------------------


class TaskWorldState:
    """Execution-grounded view of one task's machine reality."""

    def __init__(
        self,
        *,
        task_id: str | None = None,
        ports: WorldStatePorts | None = None,
        service=None,  # legacy: removed in the next boundary pass
    ) -> None:
        if ports is None and service is not None:
            ports = WorldStatePorts(
                world_state_store=getattr(service, "_world_state_store", None),
                runtime_session_store=getattr(service, "_store_runtime_sessions", None),
                event_store=getattr(service, "_store_events", None),
                mutation_store=getattr(service, "_store_mutations", None),
            )
        self.ports = ports or WorldStatePorts()
        self.task_id = task_id
        self.claims = ClaimRegistry(
            store=self.ports.world_state_store,
            scope_task_id=task_id,
        )
        self._claims_loaded = False

    async def snapshot(self, *, workspace_root: str | None = None) -> dict:
        state: dict[str, Any] = {"task_id": self.task_id}

        if not self._claims_loaded:
            await self.claims.load_from_store(self.task_id)
            self._claims_loaded = True

        # Runtime sessions alive?
        sessions = []
        store = self.ports.runtime_session_store
        if store is not None and self.task_id:
                try:
                    rows = await store.list_active(self.task_id)
                    sessions = [
                        {
                            "id": r.get("id"),
                            "runtime": r.get("runtime"),
                            "alive": bool(r.get("alive")),
                        }
                        for r in rows or []
                    ]
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    _logger.warning("world-state session query failed: %s", exc)
        state["runtime_sessions"] = sessions

        # A scheduler-triggered maintenance task receives the originating
        # WatchObserved envelope on TaskCreated/TaskStarted. Keep that bounded
        # observation in world state so verification can explain its cause
        # without reopening the global event stream or trusting prose.
        state["observations"] = []
        events = self.ports.event_store
        if events is not None and self.task_id:
                try:
                    list_trigger = getattr(events, "list_trigger_observations", None)
                    bounded = await list_trigger(self.task_id, limit=20) if callable(list_trigger) else await events.list_for_task(self.task_id)
                    for event in bounded:
                        trigger = (event.payload or {}).get("trigger_event")
                        if isinstance(trigger, dict):
                            state["observations"].append(
                                {
                                    "event_id": trigger.get("id"),
                                    "type": trigger.get("type"),
                                    "payload": dict(trigger.get("payload") or {}),
                                    "received_at": event.timestamp.isoformat(),
                                }
                            )
                except (OSError, RuntimeError, TypeError, ValueError) as exc:
                    _logger.warning("world-state observation query failed: %s", exc)

        if self.ports.world_state_store is not None and self.task_id:
            try:
                state["invariants"] = await self.ports.world_state_store.invariants_for_task(
                    self.task_id
                )
                state[
                    "invariant_results"
                ] = await self.ports.world_state_store.invariant_results_for_task(self.task_id)
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                _logger.warning("world-state invariant query failed: %s", exc)

        # Mutation pressure since last verification.
        if self.ports.mutation_store is not None and self.task_id:
            try:
                recent = await self.ports.mutation_store.list_recent_mutations(
                    self.task_id, limit=10
                )
                # Full history for truthfulness boundary (bounded query would
                # break claim-counting correctness per the audit).
                all_rows = await self.ports.mutation_store.list_for_task(self.task_id)
                state["recent_mutations"] = [
                    {
                        "resource": r.get("resource"),
                        "operation": r.get("operation"),
                        "status": r.get("status"),
                    }
                    for r in recent
                ]
                verified_claims = [
                    c
                    for c in self.claims.for_task(self.task_id)
                    if c.status == ClaimStatus.VERIFIED
                ]
                # Claims pin the event sequence at which their evidence was
                # established. Counting every mutation after *any* verified
                # claim makes a fresh claim look stale immediately and was
                # especially misleading when several claims existed. Use the
                # latest durable verification boundary; legacy claims without
                # a boundary conservatively report all completed mutations.
                boundaries = [
                    int(c.evidence["mutation_sequence"])
                    for c in verified_claims
                    if isinstance(c.evidence, dict)
                    and str(c.evidence.get("mutation_sequence", "")).isdigit()
                ]
                completed = [r for r in all_rows if r.get("status") == "COMPLETED"]
                baseline = max(boundaries, default=0)
                state["mutations_since_verified_claim"] = sum(
                    1
                    for mutation in completed
                    if mutation.get("sequence") is None or int(mutation["sequence"]) > baseline
                )
                state["last_mutation_sequence"] = max(
                    (
                        int(mutation["sequence"])
                        for mutation in completed
                        if mutation.get("sequence") is not None
                    ),
                    default=0,
                )
            except (OSError, RuntimeError, TypeError, ValueError) as exc:
                _logger.warning("world-state mutation query failed: %s", exc)

        # Dirty files (workspace vs HEAD when git present) — best effort.
        if workspace_root and os.path.isdir(workspace_root):
            state["dirty_files"] = await self._dirty_files(workspace_root)

        # Claims with statuses.
        claim_dicts = [
            {"id": c.id, "text": c.text, "status": c.status, "evidence": c.evidence}
            for c in self.claims.for_task(self.task_id)
        ]
        state["claims"] = claim_dicts
        contradicted = [c for c in claim_dicts if c["status"] == ClaimStatus.CONTRADICTED]
        stale = [c for c in claim_dicts if c["status"] == ClaimStatus.STALE]
        state["unknown"] = [c["text"] for c in stale]
        state["contradictions"] = contradicted
        return state

    @staticmethod
    async def _dirty_files(root: str) -> list[str]:
        import subprocess

        def _git():
            try:
                proc = subprocess.run(  # architecture-lint: allow subprocess-outside-approved-backends reason=read-only git observation; architecture-exception: worldstate-git-observation
                    ["git", "-C", root, "status", "--porcelain"],
                    capture_output=True,
                    text=True,
                    timeout=5,
                    check=False,
                )
                if proc.returncode == 0:
                    return [ln[3:].strip() for ln in proc.stdout.splitlines() if ln.strip()]
            except (OSError, subprocess.SubprocessError):
                return []
            return []

        # Do not initialize the process-wide default executor for this small
        # observation; embedded hosts may hang during its shutdown.
        return await run_blocking(_git)


DurableClaimRegistry = ClaimRegistry
