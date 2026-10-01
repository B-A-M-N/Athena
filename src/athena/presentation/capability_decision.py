"""Serialize one capability decision for presentation surfaces."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any

from athena.presentation.text import sanitize_terminal_text

__all__ = ["capability_decision_payload"]


def capability_decision_payload(
    record: Mapping[Any, Any],
    json_safe: Callable[[Any], Any],
) -> dict[str, Any]:
    """One canonical capability decision, without presentation-side semantics."""
    return {
        "capability_id": sanitize_terminal_text(record.get("capability_id") or "?"),
        "disposition": sanitize_terminal_text(record.get("disposition") or "unknown"),
        "reason": sanitize_terminal_text(record.get("reason") or ""),
        "evidence": [sanitize_terminal_text(item) for item in record.get("evidence") or ()][:16],
        "readiness": json_safe(record.get("readiness") or {}),
        "policy_reason": sanitize_terminal_text(record.get("policy_reason") or ""),
        "generated_tool_proof": json_safe(record.get("generated_tool_proof") or {}),
        "outcome": sanitize_terminal_text(record.get("outcome") or ""),
    }
