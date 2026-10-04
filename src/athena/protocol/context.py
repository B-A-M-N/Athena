"""Neutral contracts for explicitly attached context blocks."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Mapping

from athena.protocol.messages import Provenance, SourceType, TrustClass, utcnow

# Capability-discovery planning vocabulary lives in
# :mod:`athena.protocol.capability_discovery` and is re-exported here so
# context consumers keep a single import site.
from athena.protocol.capability_discovery import (  # noqa: F401 (re-exported)
    ActivationDecision,
    CapabilityNeed,
    CapabilityOpportunity,
    DiscoveryGap,
)

# Strategy-selection evidence lives in :mod:`athena.protocol.strategy_selection`
# and is re-exported here so context consumers keep a single import site.
from athena.protocol.strategy_selection import (  # noqa: F401 (re-exported)
    StrategySelectionRecord,
)

# Digest contracts live in :mod:`athena.protocol.context_digest`. They are
# re-exported here so block-contract consumers keep a single import site.
from athena.protocol.context_digest import (  # noqa: F401 (re-exported)
    ContextDigest,
    ContextDigestStore,
    row_to_digest,
)


@dataclass(frozen=True)
class ContextBlock:
    """One version of an explicitly attached context block."""

    id: str
    label: str
    content: str
    scope: str
    scope_id: str
    trust: TrustClass = TrustClass.AGENT_CURATED
    max_tokens: int = 2_500
    attached: bool = True
    version: int = 1
    provenance: Provenance | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utcnow)
    updated_at: datetime | None = None

    @property
    def effective_provenance(self) -> Provenance:
        if self.provenance is not None:
            return self.provenance
        return Provenance(
            source_type=SourceType.TASK if self.scope == "task" else SourceType.MEMORY,
            source_id=self.id,
            trust=self.trust,
            scope=self.scope,
            created_at=self.created_at,
        )

    def bounded_content(self) -> str:
        return self.content[: max(1, self.max_tokens) * 4]

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "content": self.content,
            "scope": self.scope,
            "scope_id": self.scope_id,
            "trust": self.trust.value,
            "max_tokens": self.max_tokens,
            "attached": self.attached,
            "version": self.version,
            "provenance": _provenance_record(self.effective_provenance),
            "metadata": dict(self.metadata),
            "created_at": self.created_at.isoformat(),
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


@dataclass(frozen=True)
class SubstantiveStrain:
    """Bounded evidence that execution quality, not formatting, is degrading."""

    repeated_failures: int = 0
    failed_repairs: int = 0
    contradictory_diagnoses: int = 0
    unchanged_verification_outcomes: int = 0
    unproductive_tool_uses: int = 0
    successful_turns: int = 0

    @property
    def score(self) -> int:
        return (
            self.repeated_failures
            + 2 * self.failed_repairs
            + 2 * self.contradictory_diagnoses
            + self.unchanged_verification_outcomes
            + self.unproductive_tool_uses
        )

    def preferred_correction(self) -> str | None:
        if self.contradictory_diagnoses or self.unchanged_verification_outcomes:
            return "new_observation_or_test"
        if self.repeated_failures or self.unproductive_tool_uses:
            return "different_capability_strategy"
        if self.failed_repairs:
            return "materially_changed_repair"
        return None

    def to_record(self) -> dict[str, Any]:
        return {
            "repeated_failures": self.repeated_failures,
            "failed_repairs": self.failed_repairs,
            "contradictory_diagnoses": self.contradictory_diagnoses,
            "unchanged_verification_outcomes": self.unchanged_verification_outcomes,
            "unproductive_tool_uses": self.unproductive_tool_uses,
            "successful_turns": self.successful_turns,
            "score": self.score,
            "preferred_correction": self.preferred_correction(),
        }


def _provenance_record(value: Provenance | None) -> dict[str, Any] | None:
    if value is None:
        return None
    return {
        "source_type": value.source_type.value,
        "source_id": value.source_id,
        "trust": value.trust.value,
        "scope": value.scope,
        "created_at": value.created_at.isoformat() if value.created_at else None,
    }


def provenance_from_mapping(data: Mapping[str, Any]) -> Provenance:
    """Rebuild a Provenance from an arbitrary mapping (e.g. store JSON)."""
    source_type = SourceType(data.get("source_type", "runtime"))
    raw_trust = data.get("trust", TrustClass.AGENT_CURATED.value)
    try:
        trust = TrustClass(raw_trust)
    except ValueError:
        trust = TrustClass.AGENT_CURATED
    created = data.get("created_at")
    if isinstance(created, str):
        created = datetime.fromisoformat(created)
    return Provenance(
        source_type=source_type,
        source_id=data.get("source_id"),
        trust=trust,
        scope=data.get("scope"),
        created_at=created,
    )


__all__ = [
    "ContextBlock",
    "ContextDigest",
    "StrategySelectionRecord",
    "CapabilityNeed",
    "DiscoveryGap",
    "ActivationDecision",
    "CapabilityOpportunity",
    "SubstantiveStrain",
    "ContextDigestStore",
    "provenance_from_mapping",
    "row_to_digest",
]
