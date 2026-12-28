"""Explicit port resources for research discovery candidates.

D-1 allowlist retirement: discovery previously reached the service facade's
private attributes directly (``service._search_content`` etc.). This port
exposes the same operations through an explicit access list.
"""

from __future__ import annotations

from typing import Any

__all__ = ["DiscoveryPorts"]


class DiscoveryPorts:
    """Research-discovery resources exposed through an allowlist."""

    _RESOURCES = {
        "search_content": "_search_content",
        "store": "_store",
        "discovery_providers": "_discovery_providers",
        "source_policy": "_source_policy",
    }

    def __init__(self, owner: Any) -> None:
        self._owner = owner

    def __getattr__(self, name: str) -> Any:
        target = self._RESOURCES.get(name)
        if target is None:
            raise AttributeError(f"discovery port is not allowed: {name}")
        return getattr(self._owner, target, None)
