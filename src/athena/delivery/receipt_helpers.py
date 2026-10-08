"""Operator-safe delivery receipt helpers (F8)."""

from __future__ import annotations

__all__ = ["_destination_identifier"]


def _destination_identifier(destination: object) -> str | None:
    """Hash a delivery destination before it enters an operator receipt."""
    value = str(destination or "")
    if not value:
        return None
    if value.startswith("destination:"):
        return value
    import hashlib

    return f"destination:{hashlib.sha256(value.encode()).hexdigest()[:24]}"
