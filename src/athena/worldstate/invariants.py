"""Pre-commit invariant set for speculative branches."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from dataclasses import dataclass
from athena.protocol.ids import new_id
from typing import TYPE_CHECKING, Any

__all__ = ["Invariant", "InvariantSet"]

if TYPE_CHECKING:  # pragma: no cover
    from athena.worldstate.store import WorldStateStore

_logger = logging.getLogger("athena.worldstate")


@dataclass
class Invariant:
    id: str
    description: str
    probe: Callable[..., Any] | None  # async callable -> bool
    required: bool = True


class InvariantSet:
    """Pre-commit safety envelope: probes run once per speculative
    experiment, after shadow execution and before commit touches
    reality (P1-22).

    The docstring previously claimed "probes run after each mutation
    batch" — no mutation boundary consumes this class. It is evaluated
    once, by the fusion orchestrator, on the shadow copy before a
    verified branch may commit.
    """

    def __init__(self, *, task_id: str | None = None, store: WorldStateStore | None = None) -> None:
        self.task_id = task_id
        self._store = store
        self.invariants: dict[str, Invariant] = {}
        self.violations: list[dict] = []
        self._pending: set[asyncio.Task] = set()

    async def add_durable(
        self,
        description: str,
        probe: Callable[..., Any] | None = None,
        *,
        invariant_id: str | None = None,
        required: bool = True,
        definition: dict[str, Any] | None = None,
    ) -> str:
        """Persist an invariant definition before exposing it as active."""
        iid = invariant_id or new_id("inv")
        if self._store is not None:
            await self._store.save_invariant(
                {
                    "id": iid,
                    "task_id": self.task_id,
                    "description": description,
                    "definition": definition or {"type": "callable"},
                    "required": required,
                }
            )
        self.invariants[iid] = Invariant(
            id=iid, description=description, probe=probe, required=required
        )
        return iid

    def add(
        self,
        description: str,
        probe: Callable[..., Any] | None = None,
        *,
        invariant_id: str | None = None,
        required: bool = True,
        definition: dict[str, Any] | None = None,
    ) -> str:
        """Ephemeral/test compatibility; production must use ``add_durable``."""
        if self._store is not None:
            raise RuntimeError("durable InvariantSet requires add_durable()")
        iid = invariant_id or new_id("inv")
        self.invariants[iid] = Invariant(
            id=iid, description=description, probe=probe, required=required
        )
        return iid

    async def flush(self) -> None:
        if self._pending:
            await asyncio.gather(*list(self._pending))

    async def check_all(self) -> dict:
        """Run every probe; ensure definitions are durable first."""
        await self.flush()
        results: list[dict] = []
        ok_all = True
        for inv in list(self.invariants.values()):
            if inv.probe is None:
                passed = False
                detail = {
                    "invariant": inv.id,
                    "description": inv.description,
                    "passed": False,
                    "error": "invariant has no executable probe",
                    "required": inv.required,
                }
                results.append(detail)
                if inv.required:
                    ok_all = False
                    self.violations.append(
                        {
                            "invariant": inv.id,
                            "description": inv.description,
                        }
                    )
                continue
            try:
                passed = bool(await inv.probe())
            except Exception as exc:  # noqa: BLE001 - invariant probes are user-defined
                passed = False
                _logger.warning("invariant %s probe failed: %s", inv.id, exc)
                results.append(
                    {
                        "invariant": inv.id,
                        "description": inv.description,
                        "passed": False,
                        "error": str(exc),
                        "required": inv.required,
                    }
                )
                if inv.required:
                    ok_all = False
                continue
            results.append(
                {
                    "invariant": inv.id,
                    "description": inv.description,
                    "passed": passed,
                    "required": inv.required,
                }
            )
            if not passed:
                if inv.required:
                    ok_all = False
                self.violations.append(
                    {
                        "invariant": inv.id,
                        "description": inv.description,
                    }
                )
        if self._store is not None and self.task_id is not None:
            for result in results:
                await self._store.record_invariant_result(
                    {
                        "id": new_id("inv-result"),
                        "invariant_id": result["invariant"],
                        "task_id": self.task_id,
                        "passed": result["passed"],
                        "error": result.get("error"),
                        "details": result,
                    }
                )
            await self.flush()
        return {"ok": ok_all, "results": results, "violations": list(self.violations)}
