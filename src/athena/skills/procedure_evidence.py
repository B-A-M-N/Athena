"""Repeatable-procedure evidence projected from a resolved transcript.

Split out of :mod:`athena.skills.candidates` at a real ownership boundary:
the candidate builder assembles proposals; this module decides what the
transcript actually proves about a reusable procedure.

The bar is deliberately higher than "this worked twice".  A candidate is
proposed only when the transcript shows both an explicit *process* signal and
an observable *verification* signal — two successful calls establish a trace,
not a reusable skill.  Promotion remains a separate, evidence-linked
decision; nothing here promotes anything.
"""

from __future__ import annotations

import json
import re
from collections.abc import Sequence
from typing import Any


__all__ = [
    "PROCESS_RE",
    "render_procedure_body",
    "evidence_refs",
    "output_shape",
    "procedure_evidence",
    "repeatable_procedure_evidence",
    "transcript_text",
]

#: An explicit process marker in the transcript (a numbered recipe, etc).
PROCESS_RE = re.compile(r"(?is)(^|\n)\s*(steps?|procedure|recipe|how to|reusable|repeat)\b")

#: Phrases that indicate the run actually validated an outcome.
_VERIFICATION_MARKERS = (
    "verify",
    "verified",
    "validated",
    "validation",
    "passed",
    "exit_code",
)

#: Phrases that indicate the run was describing a procedure, not just acting.
_PROCESS_MARKERS = ("procedure", "repeatable", "reusable", "steps")

#: Bounded transcript/history windows.
_REF_SCAN_LIMIT = 32
_MAX_EVIDENCE_REFS = 16


def transcript_text(items: Sequence[Any]) -> str:
    """Flatten a transcript into bounded plain text for marker matching.

    Transcripts reach this module in several shapes depending on which store
    produced them, so every known accessor is tried in order: an explicit
    conversation projection first, then plain text, then a result payload.
    A failing accessor is skipped rather than aborting the projection.
    """
    parts: list[str] = []
    for item in items:
        if item is None:
            continue
        if isinstance(item, str):
            parts.append(item)
            continue
        conversation_text = getattr(item, "conversation_text", None)
        if callable(conversation_text):
            try:
                value = conversation_text()
            except Exception:
                value = ""
            if isinstance(value, str) and value:
                parts.append(value)
                continue
        for getter in ("text", "content", "output"):
            if hasattr(item, getter):
                try:
                    value = getattr(item, getter)
                    if callable(value):
                        value = value()
                except Exception:
                    continue
                if isinstance(value, str) and value:
                    parts.append(value)
                    break
        else:
            for block in getattr(item, "blocks", ()) or ():
                text = getattr(block, "text", None)
                if isinstance(text, str) and text:
                    parts.append(text)
    return "\n".join(parts)


def output_shape(raw: str) -> str:
    """Describe a result payload's shape for a generated observation."""
    if not raw:
        return ""
    try:
        value = json.loads(raw)
    except (TypeError, ValueError):
        return "a non-JSON result"
    if isinstance(value, dict):
        return "object keys " + ", ".join(sorted(str(key) for key in value)[:8])
    if isinstance(value, list):
        return "array"
    return type(value).__name__


def procedure_evidence(transcript: Sequence[Any], calls: Sequence[Any]) -> dict[str, Any]:
    """Describe the repeatable procedure the transcript demonstrates.

    The generated text deliberately instructs substitution of task-local
    values and inspection of each result: a draft skill must not silently
    encode one run's concrete arguments as if they were the procedure.
    """
    from athena.protocol.messages import CapabilityResultBlock

    results: dict[str, Any] = {}
    text = transcript_text(transcript).casefold()
    for item in transcript:
        for block in getattr(item, "blocks", ()):
            if isinstance(block, CapabilityResultBlock) and block.ok:
                results[block.call_id] = block
    steps: list[str] = []
    observations: list[str] = []
    capabilities: list[str] = []
    for index, call in enumerate(calls, 1):
        arguments = dict(getattr(call, "arguments", {}) or {})
        operation = str(arguments.get("operation") or "call")
        keys = sorted(str(key) for key in arguments if key != "operation")
        capability = str(call.capability_id)
        if capability not in capabilities:
            capabilities.append(capability)
        suffix = f"; named inputs: {', '.join(keys)}" if keys else ""
        steps.append(
            f"{index}. Use `{capability}` ({operation}){suffix}; substitute task-local values."
        )
        result = results.get(getattr(call, "call_id", ""))
        shape = output_shape(getattr(result, "output", "") if result else "")
        observations.append(
            f"`{capability}` returns a successful result"
            + (f" with shape {shape}" if shape else "")
            + "; inspect it before continuing."
        )
    verification = (
        "Confirm the final result against the task's acceptance criteria and any "
        "independent test/check output."
        if any(marker in text for marker in ("verify", "validated", "passed", "test", "check"))
        else "Run an independent check of the intended outcome before reporting success."
    )
    return {
        "capabilities": capabilities,
        "steps": steps,
        "observations": observations,
        "verification": verification,
        "stopping": "Stop after the independent check passes; stop and preserve diagnostics on failure.",
    }


def repeatable_procedure_evidence(
    transcript: Sequence[Any],
    evidence: Sequence[Any],
    *,
    objective: str = "",
) -> bool:
    """Whether this transcript supports proposing a reusable procedure.

    Two successful calls establish a trace, not a reusable skill: an explicit
    process signal *and* an observable validation signal are both required
    before a draft is even proposed.  Durable promotion stays separate.
    """
    if not evidence:
        return False
    text = transcript_text(transcript).casefold()
    objective_text = objective.casefold()
    has_process = bool(PROCESS_RE.search(text)) or any(
        marker in text or marker in objective_text for marker in _PROCESS_MARKERS
    )
    has_verification = any(
        marker in text or marker in objective_text for marker in _VERIFICATION_MARKERS
    )
    return has_process and has_verification and len(evidence) >= 1


def evidence_refs(transcript: Sequence[Any]) -> list[str]:
    """Bounded, deduplicated evidence references from a transcript."""
    refs: list[str] = []
    for item in transcript[:_REF_SCAN_LIMIT]:
        ref = getattr(item, "id", None)
        if ref is None:
            for block in getattr(item, "blocks", ()) or ():
                if getattr(block, "type", "") != "capability_result":
                    continue
                block_ref = getattr(block, "call_id", None)
                if block_ref:
                    refs.append(str(block_ref))
        if ref:
            refs.append(str(ref))
    return list(dict.fromkeys(refs))[:_MAX_EVIDENCE_REFS]


def _slug(text: str) -> str:
    """Bounded, filesystem-safe heading slug for a draft skill."""
    cleaned = re.sub(r"[^a-zA-Z0-9_-]+", "-", text.strip().lower()).strip("-")
    return cleaned[:64] or "reusable-procedure"


def render_procedure_body(objective: str, transcript: Sequence[Any], *, calls) -> str:
    body = (
        "# " + _slug(objective) + "\n\n"
        "> Proposed by Athena from task self-improvement. Guidance only; it "
        "does not execute code beyond your normal capabilities.\n\n"
        "## Objective\n"
        "Follow this procedure when the task matches:\n\n"
        "> " + objective.strip() + "\n\n"
        "## Procedure\n"
        "1. Identify the concrete inputs for the task.\n"
        "2. Apply the distilled capability sequence below, adapting to context.\n"
        "3. Verify the outcome before finishing.\n"
    )
    evidence = list(calls)
    if evidence:
        procedure = procedure_evidence(transcript, evidence)
        body += "\n## Applicability\n\n"
        body += f"- Apply when the objective matches: {objective.strip()}\n"
        body += "- Required native capabilities: " + ", ".join(procedure["capabilities"]) + ".\n"
        body += "\n## Operational procedure\n\n"
        for step in procedure["steps"]:
            body += f"{step}\n"
        body += "\n## Expected observations\n\n"
        for observation in procedure["observations"]:
            body += f"- {observation}\n"
        body += "\n## Verification and stopping\n\n"
        body += "- " + procedure["verification"] + "\n"
        body += "- " + procedure["stopping"] + "\n"
        body += (
            "\nThe original transcript and result records remain separate evidence for review.\n"
        )
    return body
