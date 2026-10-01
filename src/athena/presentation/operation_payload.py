"""Serialize the active operation for the native bridge."""

from __future__ import annotations

from typing import Any

from athena.presentation.text import sanitize_terminal_text

__all__ = ["operation_payload"]


def operation_payload(active: Any) -> dict[str, Any] | None:
    """Serialize the active operation, including its own streamed output."""
    if active is None:
        return None
    return {
        "id": sanitize_terminal_text(active.id),
        "label": sanitize_terminal_text(active.label),
        "capability": sanitize_terminal_text(active.label),
        "operation": sanitize_terminal_text(active.detail),
        "target": sanitize_terminal_text(active.target),
        "state": sanitize_terminal_text(active.state),
        "action_kind": sanitize_terminal_text(active.action_kind),
        "mutation_state": sanitize_terminal_text(active.mutation_state),
        "progress": sanitize_terminal_text(active.progress),
        "progress_value": active.progress_value,
        "progress_determinate": active.progress_determinate,
        # Operation-owned output, not the global stream. Every line here is
        # one this operation emitted, so the native monitor cannot attribute
        # another actor's trace to the active operation.
        "output": [
            sanitize_terminal_text(item)
            for item in list(active.output)[-16:] + list(active.error)[-8:]
        ],
    }
