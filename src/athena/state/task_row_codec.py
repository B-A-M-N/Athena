"""Decoding helpers for durable task rows."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from athena.state.sessions import _JSON_FIELDS

__all__ = ["decode_task_row", "parse_iso"]


def parse_iso(value: str | None) -> datetime | None:
    """Parse a durable UTC timestamp, normalizing legacy naive values."""
    if not value:
        return None
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def decode_task_row(row: dict[str, Any]) -> dict[str, Any]:
    """Decode the durable JSON columns owned by the task row contract."""
    for key in _JSON_FIELDS:
        value = row.get(key)
        if value:
            try:
                row[key] = json.loads(value)
            except (TypeError, ValueError):
                pass
    return row
