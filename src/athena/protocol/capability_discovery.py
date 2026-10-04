"""Neutral contracts for capability-discovery and activation planning.

Split out of :mod:`athena.protocol.context` at a real ownership boundary:
context.py owns the contracts describing what a caller attaches to a
compiled context, while this module owns the planning vocabulary the
strategy selector uses to decide *which capability is worth discovering and
whether activating it is justified*.

None of these are authorities. A ``CapabilityNeed`` is an observation, a
``DiscoveryGap`` is the absence of an observation, an ``ActivationDecision``
records a bounded judgement, and a ``CapabilityOpportunity`` is a candidate
with its evidence attached. Each is evidence for a later governed decision,
never the decision itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = ["ActivationDecision", "CapabilityNeed", "CapabilityOpportunity", "DiscoveryGap"]


@dataclass(frozen=True)
class CapabilityNeed:
    """An observed requirement for a capability, independent of prompt words."""

    need_id: str
    kind: str
    description: str
    required_capability: str | None = None
    evidence: tuple[str, ...] = ()

    def to_record(self) -> dict[str, Any]:
        return {
            "need_id": self.need_id,
            "kind": self.kind,
            "description": self.description,
            "required_capability": self.required_capability,
            "evidence": list(self.evidence),
        }


@dataclass(frozen=True)
class DiscoveryGap:
    """A capability gap established from observed execution evidence."""

    gap_id: str
    required_capability: str
    reason: str
    evidence: tuple[str, ...] = ()
    kind: str = "missing_affordance"

    def to_record(self) -> dict[str, Any]:
        return {
            "gap_id": self.gap_id,
            "required_capability": self.required_capability,
            "reason": self.reason,
            "evidence": list(self.evidence),
            "kind": self.kind,
        }


@dataclass(frozen=True)
class ActivationDecision:
    """Observable disposition of one capability opportunity; not an invocation."""

    capability_id: str
    disposition: str
    reason: str
    evidence: tuple[str, ...] = ()
    need_id: str | None = None
    gap_id: str | None = None

    def to_record(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "disposition": self.disposition,
            "reason": self.reason,
            "evidence": list(self.evidence),
            "need_id": self.need_id,
            "gap_id": self.gap_id,
        }


@dataclass(frozen=True)
class CapabilityOpportunity:
    """A bounded opportunity discovered from needs, gaps, and current fabric."""

    capability_id: str
    source: str
    reason: str
    evidence: tuple[str, ...] = ()
    need_id: str | None = None
    gap_id: str | None = None

    def to_record(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "source": self.source,
            "reason": self.reason,
            "evidence": list(self.evidence),
            "need_id": self.need_id,
            "gap_id": self.gap_id,
        }
