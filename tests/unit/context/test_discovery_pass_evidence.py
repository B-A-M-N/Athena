"""Discovery pass evidence reaches StrategyAffordance.proof (item 13)."""

from __future__ import annotations

from athena.context.compiler import _strategy_affordance
from athena.protocol.capabilities import CapabilityDescriptor


def test_discovery_pass_lands_in_proof():
    descriptor = CapabilityDescriptor(
        id="fs",
        description="filesystem",
        input_schema={},
    )
    record = {
        "id": "fs",
        "description": "filesystem",
        "effects": ["read_local"],
        "scope": "system",
        "score": 1.0,
        "optimizer": {},
        "availability": "available",
        "tags": [],
        "output_schema": {},
        "discovery_pass": "broad",
    }
    affordance = _strategy_affordance(descriptor, record)
    assert affordance.proof.get("discovery_pass") == "broad"


def test_primary_pass_also_recorded():
    descriptor = CapabilityDescriptor(
        id="git",
        description="git",
        input_schema={},
    )
    record = {
        "id": "git",
        "description": "git",
        "effects": ["read_local"],
        "scope": "system",
        "score": 2.0,
        "optimizer": {},
        "availability": "available",
        "tags": [],
        "output_schema": {},
        "discovery_pass": "primary",
    }
    affordance = _strategy_affordance(descriptor, record)
    assert affordance.proof.get("discovery_pass") == "primary"
