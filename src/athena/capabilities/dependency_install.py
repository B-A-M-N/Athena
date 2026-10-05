"""Dependency install environment reconstruction and cleanup."""

from __future__ import annotations

import shlex
import sys

from athena.execution.dependencies import dependency_environment_id
from typing import Any, Mapping






def _requested_environment_id(
    lock: Mapping[str, Any], manager: str, name: str, version: str
) -> str:
    """Address a candidate environment before it mutates the active lock.

    Install is copy-on-write: an existing environment identity is never
    reused as the mutation target.  The candidate address includes the lock
    snapshot and request, so a failed install can only leave an unreferenced
    candidate environment; the currently activated environment remains valid.
    """
    return dependency_environment_id(
        {
            "format": 2,
            "fingerprint_version": 2,
            "manager": manager,
            "name": name,
            "version": version,
            "packages": lock.get("packages") or {},
        }
    )

__all__ = ["_reinstall_command"]




def _reinstall_command(
    dependency_manager: Any,
    *,
    target: str,
    record: Mapping[str, Any],
) -> str:
    """Return the shell source that reconstructs one locked root."""
    name = str(record.get("name") or "")
    resolved = str(record.get("resolved_version") or "")
    package = dependency_manager.package_spec(name, resolved) if resolved else name
    if str(record.get("manager")) == "node":
        return (
            f"npm install --ignore-scripts --no-audit --no-fund "
            f"--prefix {shlex.quote(target)} {shlex.quote(package)}"
        )
    return (
        f"{shlex.quote(sys.executable)} -m pip install --disable-pip-version-check "
        f"--no-input --target {shlex.quote(target)} {shlex.quote(package)}"
    )


