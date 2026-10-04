"""Skill self-improvement seeding (SPEC 26, BUILDSPEC 68).

Proposes new :class:`SkillCandidate` drafts from successful task transcripts.
Candidates are drafts only — they are never auto-written or auto-promoted
(BHV-107). A follow-on validation + explicit promotion (see :mod:`lifecycle`)
decides whether they become active skills.
"""

from __future__ import annotations

import re
from dataclasses import replace
from typing import Any, Sequence

from athena.skills.procedure_evidence import (
    render_procedure_body,
    _slug as slug,
    PROCESS_RE as _PROCESS_RE,
    transcript_text as _transcript_text,
    evidence_refs as _evidence_refs,
    procedure_evidence as _procedure_evidence,
    repeatable_procedure_evidence as _repeatable_procedure_evidence,
)
from athena.skills.candidate_model import SkillCandidate
from athena.skills.models import Skill

_EXECUTION_MARKERS = (
    "capability_call",
    "CapabilityCallBlock",
    "capability_call:",  # rendered Message.text() copies carry this prefix
    "stdout",
    "exit_code",
    "execution ",
)

_OBJECTIVE_TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,}")
_TRIGGER_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "for",
        "from",
        "in",
        "into",
        "of",
        "on",
        "or",
        "the",
        "to",
        "with",
    }
)
_TRIGGER_GENERIC = frozenset(
    {
        "apply",
        "check",
        "do",
        "execute",
        "follow",
        "get",
        "handle",
        "inspect",
        "make",
        "process",
        "read",
        "run",
        "show",
        "task",
        "test",
        "use",
        "verify",
        "work",
    }
)
_TRIGGER_FILE_PARTS = frozenset(
    {
        "cfg",
        "css",
        "go",
        "html",
        "ini",
        "js",
        "json",
        "jsx",
        "lock",
        "md",
        "py",
        "rs",
        "toml",
        "ts",
        "tsx",
        "txt",
        "yaml",
        "yml",
    }
)


def _objective_of(task: Any) -> str:
    if isinstance(task, str):
        return task.strip()
    for attr in ("objective", "goal", "prompt", "description"):
        value = getattr(task, attr, None)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def _task_id_of(task: Any) -> str:
    if isinstance(task, str):
        return "task_proposed"
    for attr in ("task_id", "id"):
        value = getattr(task, attr, None)
        if value:
            return str(value)
    return "task_proposed"


def _objective_tokens(objective: str) -> list[str]:
    return _OBJECTIVE_TOKEN_RE.findall(objective.lower())


def _triggers(objective: str) -> tuple[str, ...]:
    tokens: list[str] = []
    for token in _objective_tokens(objective):
        if (
            len(token) < 3
            or token in _TRIGGER_STOPWORDS
            or token in _TRIGGER_GENERIC
            or token in _TRIGGER_FILE_PARTS
        ):
            continue
        # Filenames, paths, UUID-like values, and task ids are evidence
        # details, not durable activation vocabulary.
        if "/" in token or "\\" in token or token.isdigit() or re.search(r"\d{2,}", token):
            continue
        if token.startswith(("task-", "call-", "run-", "msg-")):
            continue
        if token not in tokens:
            tokens.append(token)
    return tuple(tokens[:5])


def _confidence(transcript: Sequence[Any], result: Any) -> float:
    items = list(transcript)
    if result is not None:
        items.append(result)
    if not items:
        return 0.1
    length = len(items)
    base = min(0.8, 0.3 + length * 0.05)
    markers = sum(_marker_score(item) for item in items)
    return min(0.98, round(base + markers * 0.05, 2))


def _marker_score(item: Any) -> float:
    text = _transcript_text([item])
    if not text:
        return 0.0
    score = 0.0
    if any(m in text for m in _EXECUTION_MARKERS):
        score += 0.5
    if _PROCESS_RE.search(text):
        score += 0.3
    return score


async def candidates_from_task(
    task: Any,
    transcript: Sequence[Any],
    result: Any = None,
    *,
    min_confidence: float = 0.4,
    target_skill: Skill | None = None,
) -> list[SkillCandidate]:
    """Propose candidate skill drafts from a completed task transcript.

    Heuristic: if the transcript exhibits a worked, repeatable procedure
    (execution + process markers), it proposes a single draft. Returns an empty
    list when there is nothing reusable.
    """
    objective = _objective_of(task)
    if not objective or _is_ephemeral_objective(objective):
        return []

    evidence = _successful_ordinary_calls(transcript)
    if _successful_excluded_calls(transcript):
        # Task-local synthesis/workflow/delegation is not portable prose. The
        # workflow learner owns deterministic native-call sequences; until an
        # excluded dependency is promoted or replaced, retain only the task
        # evidence and do not emit an incomplete skill.
        return []
    if not _repeatable_procedure_evidence(transcript, evidence, objective=objective):
        return []

    confidence = _confidence(transcript, result)
    if confidence < min_confidence:
        return []

    procedure = _procedure_evidence(transcript, evidence)
    status = getattr(getattr(result, "status", None), "value", getattr(result, "status", None))
    task_status = str(status or "unknown")
    verification_receipts = getattr(result, "verification_receipts", None)
    if verification_receipts is None and isinstance(result, dict):
        verification_receipts = result.get("verification_receipts")
    semantic_status = (
        "verified" if task_status == "COMPLETE" and verification_receipts else "unverified"
    )
    draft = Skill(
        id="",
        name=slug(objective),
        description=f"Reusable procedure derived from: {objective[:140].strip()}",
        body=render_procedure_body(
            objective, transcript, calls=_successful_ordinary_calls(transcript)
        ),
        triggers=_triggers(objective),
        scope="user",
        version=1,
        source=None,
        enabled=True,
        metadata={
            "provenance": "candidate",
            "athena": {
                "proposal_confidence": confidence,
                "evidence": {
                    "task_status": task_status,
                    "verification_receipts": verification_receipts or [],
                    "semantic_status": semantic_status,
                },
                "procedure": procedure,
            },
        },
    )
    candidate = SkillCandidate(
        draft=draft,
        source_task_id=_task_id_of(task),
        target_skill=getattr(target_skill, "id", None),
        rationale=(
            "Observed failure while using an existing skill; propose a targeted "
            "successor that preserves the prior procedure and addresses the new evidence."
            if target_skill is not None
            else "Task transcript exhibited a repeatable procedure worth preserving as "
            "agent-curated guidance."
        ),
        evidence=tuple(_evidence_refs(transcript)),
        confidence=confidence,
        target_skill_version=(
            int(getattr(target_skill, "version", 1) or 1) if target_skill is not None else None
        ),
    )
    if target_skill is not None:
        draft = replace(
            draft,
            id=target_skill.id,
            name=target_skill.name,
            version=target_skill.version,
            metadata={
                **dict(draft.metadata),
                "athena": {
                    **dict((draft.metadata.get("athena") or {})),
                    "refinement_of": {
                        "skill_id": target_skill.id,
                        "version": target_skill.version,
                    },
                },
            },
        )
        candidate = replace(candidate, draft=draft)
    return [candidate]


def _is_ephemeral_objective(objective: str) -> bool:
    return bool(
        re.fullmatch(
            r"\s*(?:hi|hello|hey|yo|thanks|thank you|good morning|good afternoon|"
            r"good evening|goodbye|bye|how are you|what(?:'s| is) up)[!.? ]*",
            objective,
            re.IGNORECASE,
        )
    )


def _successful_ordinary_calls(transcript: Sequence[Any]) -> list[Any]:
    from athena.protocol.messages import CapabilityCallBlock, CapabilityResultBlock

    calls: dict[str, Any] = {}
    results: dict[str, Any] = {}
    for item in transcript:
        for block in getattr(item, "blocks", ()):
            if isinstance(block, CapabilityCallBlock):
                calls[block.call_id] = block
            elif isinstance(block, CapabilityResultBlock):
                results[block.call_id] = block
    return [
        call
        for call in calls.values()
        if call.capability_id not in {"delegate", "workflow", "scratch", "synthesis", "capsule"}
        and getattr(results.get(call.call_id), "ok", False)
    ]


def _successful_excluded_calls(transcript: Sequence[Any]) -> list[Any]:
    from athena.protocol.messages import CapabilityCallBlock, CapabilityResultBlock

    excluded = {"delegate", "workflow", "scratch", "synthesis", "capsule"}
    calls: dict[str, Any] = {}
    results: dict[str, Any] = {}
    for item in transcript:
        for block in getattr(item, "blocks", ()):
            if isinstance(block, CapabilityCallBlock) and block.capability_id in excluded:
                calls[block.call_id] = block
            elif isinstance(block, CapabilityResultBlock):
                results[block.call_id] = block
    return [call for call in calls.values() if getattr(results.get(call.call_id), "ok", False)]


__all__ = ["SkillCandidate", "candidates_from_task"]
