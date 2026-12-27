"""AVI-R92-016-U1: structured execution-proposal projection.

The documented Aviarchy integration contract (AVI-R84-015) reads an
execution proposal from the terminal result's ``proposal`` metadata. The
kernel never populated that field from live model output, so the
projection only existed inside Aviarchy's Gate-4 qualification harness.

This module owns the projection in Athena's finalization layer: the
model is instructed (via the integration's prompt) to END its final
message with a single line of proposal JSON; this helper extracts the
LAST well-formed proposal line from the task's TaskMessage events.

Recognition stays strictly bounded: unshaped text is never admitted, and
the caller (Aviarchy's ``parseAthenaExecutionProposal``) remains the only
recognition/authorization authority — a proposal surfaced here is DATA
for the peer to validate, never an executed instruction.
"""

from __future__ import annotations

import json
from typing import Any

__all__ = ["extract_execution_proposal", "PROPOSAL_KIND"]

PROPOSAL_KIND = "athena-execution-proposal"


def _iter_task_message_texts(events: Any) -> list[str]:
    """Return the conversation texts of TaskMessage events in order."""
    texts: list[str] = []
    if events is None:
        return texts
    for event in events:
        payload = getattr(event, "payload", None)
        if payload is None and isinstance(event, dict):
            payload = event.get("payload")
        if not isinstance(payload, dict):
            continue
        if payload.get("type") == "TaskMessage" or getattr(event, "type", None) == "TaskMessage":
            text = payload.get("text")
            if isinstance(text, str) and text:
                texts.append(text)
    return texts


def extract_execution_proposal(final_texts: list[str] | Any) -> dict[str, Any] | None:
    """Extract the LAST valid structured proposal line from final messages.

    ``final_texts`` is either a list of message texts or an iterable of
    event objects carrying ``payload.text``. Returns ``None`` when no
    line is a JSON object of kind ``athena-execution-proposal`` — a
    malformed candidate never invents a proposal.
    """
    if final_texts is None:
        return None
    if isinstance(final_texts, (str, bytes)):
        texts = [final_texts.decode("utf-8") if isinstance(final_texts, bytes) else final_texts]
    else:
        texts = _iter_task_message_texts(final_texts) if not all(isinstance(t, str) for t in final_texts) else list(final_texts)
    for text in reversed(texts):
        for line in reversed(text.splitlines()):
            line = line.strip()
            if not line.startswith('{"kind"'):
                continue
            try:
                candidate = json.loads(line)
            except (ValueError, TypeError):
                continue
            if isinstance(candidate, dict) and candidate.get("kind") == PROPOSAL_KIND:
                return candidate
    return None
