"""Neutral scope and dependency contracts used by affordance consumers."""

from __future__ import annotations

from enum import Enum

from athena.protocol.capability_inventory import (  # noqa: F401
    DependencyRequirement,
    EffectiveCapability,
    EffectiveCapabilityInventory,
)


class AffordanceScope(str, Enum):
    SCRATCH = "scratch"
    TASK = "task"
    CANDIDATE = "candidate"
    PROJECT = "project"
    USER = "user"
    SYSTEM = "system"



__all__ = [
    "AffordanceScope",
    "DependencyRequirement",
    "EffectiveCapability",
    "EffectiveCapabilityInventory",
]
