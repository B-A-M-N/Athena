"""Versioned effective-inventory projection shared by context consumers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from athena.protocol.capabilities import CapabilityDescriptor

__all__ = ["EffectiveCapabilityInventory", "EffectiveCapability"]


@dataclass(frozen=True)
class DependencyRequirement:
    """A dependency request that can be inspected/resolved by policy."""

    name: str
    manager: str = "python"
    version: str | None = None
    reason: str = ""
    required_for: str | None = None

    def key(self) -> str:
        return f"{self.manager}:{self.name}:{self.version or '*'}"


@dataclass(frozen=True)
class EffectiveCapability:
    descriptor: CapabilityDescriptor
    dependency_ready: bool
    environment_compatible: bool
    policy_reason: str = "permitted"

    @property
    def id(self) -> str:
        return self.descriptor.id

    @property
    def available(self) -> bool:
        # Policy denial is hard unavailability.  This keeps available-
        # capability and resource-class projections truthful automatically.
        return (
            self.dependency_ready
            and self.environment_compatible
            and self.policy_reason in {"", "permitted"}
        )

    def to_record(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "available": self.available,
            "dependency_ready": self.dependency_ready,
            "environment_compatible": self.environment_compatible,
            "policy_reason": self.policy_reason,
        }


@dataclass(frozen=True)
class EffectiveCapabilityInventory:
    """One scope- and policy-filtered view of the fabric at one generation."""

    fabric_generation: int
    registry_generation: int
    policy_revision: str
    environment_fingerprint: str
    capabilities: tuple[EffectiveCapability, ...]

    @property
    def available_capabilities(self) -> tuple[str, ...]:
        return tuple(item.id for item in self.capabilities if item.available)

    @property
    def resource_classes(self) -> tuple[str, ...]:
        """Canonical resource-class values from available descriptors."""
        from athena.protocol.capabilities import ResourceClass

        seen: set[ResourceClass] = set()
        for item in self.capabilities:
            if not item.available:
                continue
            seen.update(item.descriptor.resolve_resources())
        return tuple(sorted(item.value for item in seen))

    @property
    def denied_capabilities(self) -> tuple[str, ...]:
        return tuple(
            item.id for item in self.capabilities if item.policy_reason not in {"", "permitted"}
        )

    def capability(self, capability_id: str) -> EffectiveCapability | None:
        return next(
            (item for item in self.capabilities if item.id == capability_id),
            None,
        )

    @property
    def cache_key(self) -> tuple[Any, ...]:
        return (
            "effective_capability_inventory",
            self.fabric_generation,
            self.registry_generation,
            self.policy_revision,
            self.environment_fingerprint,
            tuple((item.id, item.available, item.policy_reason) for item in self.capabilities),
        )

    def to_record(self) -> dict[str, Any]:
        encoded = json.dumps(
            [item.to_record() for item in self.capabilities],
            sort_keys=True,
            separators=(",", ":"),
        ).encode()
        return {
            "fabric_generation": self.fabric_generation,
            "registry_generation": self.registry_generation,
            "policy_revision": self.policy_revision,
            "environment_fingerprint": self.environment_fingerprint,
            "capabilities": [item.to_record() for item in self.capabilities],
            "available_capabilities": list(self.available_capabilities),
            "denied_capabilities": list(self.denied_capabilities),
            "fingerprint": hashlib.sha256(encoded).hexdigest(),
        }
