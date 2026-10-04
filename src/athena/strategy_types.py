"""Typed advisory records shared by strategy and turn-intent modules.

Split out of :mod:`athena.strategy` so the turn-intent classifier can declare
its return type without importing the strategy module that composes it.
"""

from __future__ import annotations

from dataclasses import dataclass

from athena.strategy_constants import MAY_REQUIRE_OBSERVATION_OR_ACTION

__all__ = ["TurnIntent"]


@dataclass(frozen=True)
class TurnIntent:
    """The deterministic frame of a user turn.

    This is deliberately a small classifier, not an execution planner.  Its
    authoritative output is the narrow binary in ``channel``: either the turn
    is *definitely* a self-contained response-only exchange, or it may require
    observation or action and stays tool-eligible.  The fine-grained ``kind``
    remains as advisory strategy metadata; it is no longer authority over
    whether the model may call capabilities.
    """

    kind: str
    requires_observable_work: bool
    rationale: str
    channel: str = MAY_REQUIRE_OBSERVATION_OR_ACTION
