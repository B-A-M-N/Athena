"""Explicit port resources for the pack activation mechanisms.

D-1 allowlist retirement: pack activation previously reached the service
facade's private attributes directly (``host._hook_outbox`` etc.), which the
architecture ratchet tracks as migration debt. These ports expose the same
resources through an explicit, allowlisted access list — the pack code reads
``ports.hook_outbox`` and the port resolves the facade's private attribute,
keeping the facade's encapsulation authority in ONE reviewed place.
"""

from __future__ import annotations

from typing import Any

__all__ = ["PackActivationPorts"]


class PackActivationPorts:
    """Read/write pack-activation resources exposed through an allowlist."""

    _RESOURCES = {
        "event_store": "_event_store",
        "task_intake": "_task_intake",
        "task_lookup": "_task_lookup",
        "workspace": "_workspace",
        "workflow_store": "_workflow_store",
        "hook_contracts": "_hook_contracts",
        "hook_callbacks": "_hook_callbacks",
        "hook_outbox": "_hook_outbox",
        "hook_events_seen": "_hook_events_seen",
        "resolve_hook_workflow": "_resolve_hook_workflow",
        "mcp_adapter": "_mcp_adapter",
        "mcp_client_sink": "_mcp_client_sink",
        "mcp_client_factory": "_mcp_client_factory",
        "fabric": "_fabric",
        "dispatcher": "_dispatcher",
        "skill_lifecycle": "_skill_lifecycle",
        "activation_state": "_activation_state",
    }

    def __init__(self, owner: Any) -> None:
        self._owner = owner

    def __getattr__(self, name: str) -> Any:
        target = self._RESOURCES.get(name)
        if target is None:
            raise AttributeError(f"pack activation port is not allowed: {name}")
        return getattr(self._owner, target, None)
