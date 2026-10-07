"""F6: operation-level readiness for mixed-operation native capabilities.

A capability family can have operations with heterogeneous external
prerequisites (e.g. HTTP vs ss-backed listeners).  A coarse family-level
availability marker conflates "the object exists" with "this operation can
actually run here."
"""

from __future__ import annotations

import shutil

__all__ = ["command_readiness", "network_operation_readiness", "service_operation_readiness"]


def command_readiness(executable: str) -> dict[str, str | None]:
    """Return a single tool-dependency readiness record."""
    found = shutil.which(executable) is not None
    return {
        "status": "available" if found else "unavailable",
        "reason": None if found else f"{executable} is not installed",
    }


def network_operation_readiness() -> dict[str, dict[str, str | None]]:
    """Network capability per-operation readiness (F6)."""
    return {
        "http": {"status": "available", "reason": None},
        "http_transaction": {"status": "available", "reason": None},
        "tcp_connect": {"status": "available", "reason": None},
        "dns": {"status": "available", "reason": None},
        "listeners": command_readiness("ss"),
        "connections": command_readiness("ss"),
        "ping": command_readiness("ping"),
    }


def service_operation_readiness() -> dict[str, dict[str, str | None]]:
    """Service capability per-operation readiness (F6)."""
    systemctl = command_readiness("systemctl")
    journalctl = command_readiness("journalctl")
    return {
        "list": dict(systemctl),
        "status": dict(systemctl),
        "logs": dict(journalctl),
        "start": dict(systemctl),
        "stop": dict(systemctl),
        "restart": dict(systemctl),
        "reload": dict(systemctl),
        "enable": dict(systemctl),
        "disable": dict(systemctl),
        "mask": dict(systemctl),
        "unmask": dict(systemctl),
        "service_transaction": dict(systemctl),
    }
