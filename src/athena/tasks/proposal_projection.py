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

__all__ = [
    "extract_proposal",
    "extract_execution_proposal",
    "extract_research_proposal",
    "PROPOSAL_KIND",
    "RESEARCH_PROPOSAL_KIND",
]

PROPOSAL_KIND = "athena-execution-proposal"

# Edit 3.2: the governed Athena -> Noesis research offload channel. The
# model ends its final message with a research-proposal line; Aviarchy's
# offload bridge validates and drives the Noesis run — the proposal is
# DATA, never an executed instruction.
RESEARCH_PROPOSAL_KIND = "athena-research-proposal"

_PROPOSAL_KINDS = (PROPOSAL_KIND, RESEARCH_PROPOSAL_KIND)

# The research-proposal schema (documented in the Aviarchy orchestrator
# prompt template):
# {
#   "kind": "athena-research-proposal",
#   "version": 1,
#   "projectId": "<uuid>",
#   "proposalId": "prop_res_1",
#   "workScope": "investigate",            # investigate | review | write
#   "detail": "comprehensive",             # adaptive|brief|standard|comprehensive
#   "effort": "high",                      # auto|low|medium|high|max
#   "writeFormat": "design",               # Noesis WriteFormat enum, optional
#   "objective": "Investigate root cause and failure modes of ...",
#   "attachPaths": ["packages/core/src/chat/service.ts"]  # optional, bounded
# }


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


def extract_proposal(final_texts: list[str] | Any) -> dict[str, Any] | None:
    """Extract the LAST valid structured proposal line of ANY known kind.

    Whichever proposal the model ended its turn with wins: the scan walks
    reversed messages and reversed lines and returns the first candidate
    whose ``kind`` is a known proposal kind. Malformed candidates never
    invent a proposal.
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
            if isinstance(candidate, dict) and candidate.get("kind") in _PROPOSAL_KINDS:
                return candidate
    return None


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


def extract_research_proposal(final_texts: list[str] | Any) -> dict[str, Any] | None:
    """Extract the LAST valid research-proposal line from final messages.

    Same recognition contract as :func:`extract_execution_proposal`, but
    for the ``athena-research-proposal`` kind that drives Aviarchy's
    governed Noesis offload. Malformed candidates never invent one.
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
            if isinstance(candidate, dict) and candidate.get("kind") == RESEARCH_PROPOSAL_KIND:
                return candidate
    return None
