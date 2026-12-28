"""Doctor-facing sandbox profile for the CLI startup doctor.

Lives in the service package so the CLI (interface) never imports the
execution authority package directly (interface-authority-import); the
service layer already owns the execution boundary.
"""

from __future__ import annotations

from typing import Any

from athena.execution.sandbox_doctor import (
    profile_requires_restricted_execution,
    sandbox_status,
)

__all__ = ["doctor_sandbox_profile"]


def doctor_sandbox_profile(config: Any = None) -> dict[str, Any]:
    """Return the sandbox status plus the restricted-execution requirement."""
    status = sandbox_status(config)
    status["requires_restricted_execution"] = profile_requires_restricted_execution(config)
    return status
