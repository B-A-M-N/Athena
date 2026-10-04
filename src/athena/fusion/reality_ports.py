"""Typed ports for the execution authority's reality boundary.

Split out of :mod:`athena.fusion.ports` at a real ownership boundary: that
module assembles the *dependency bundle* Fusion is composed with, while this
module declares the shapes of the two authority boundaries Fusion must talk
to -- candidate verification and reality routing.

Declaring them separately keeps the structural protocols with the concern they
describe, and lets a test or alternative composition satisfy the port without
importing the bundle.
"""

from __future__ import annotations

from typing import Any, Protocol

__all__ = ["CandidateVerifierPort", "RealityGatePort"]


class CandidateVerifierPort(Protocol):
    """Protocol for the canonical candidate verifier service."""

    async def verify_candidate(self, *args: Any, **kwargs: Any) -> list[dict]: ...

    async def impact_for(self, root: str, changed_resources: tuple[str, ...]) -> dict: ...


class RealityGatePort(Protocol):
    """Protocol for the execution authority's candidate routing boundary."""

    def active_branch(self, task_id: str) -> Any | None: ...

    async def deactivate_branch(self, task_id: str) -> None: ...
