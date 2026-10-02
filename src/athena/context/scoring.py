"""Shared scoring and classification helpers for context compilation.

Owned by neither the compiler nor retrieval; these are pure functions.
Extracted from the compiler to remove dynamic owner-backimports (review
item 15).
"""

from __future__ import annotations

import re
from typing import Any

MEMORY_SCOPE_WEIGHTS = {
    "SESSION": 1.0,
    "TASK": 0.95,
    "JOB": 0.9,
    "PROJECT": 0.6,
    "USER": 0.45,
    "GLOBAL": 0.3,
}

# WORK-mode floor: a memory must overlap at least this fraction of the
# objective's tokens to earn context space on an ordinary work turn.
WORK_MATCH_FLOOR = 0.34

DEFAULT_FALLBACK_BUNDLE: tuple[str, ...] = ("fs", "git", "capabilities")


def objective_tokens(objective: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(objective or "").casefold()))


def strong_matches(objective: str, records: list[Any]) -> list[Any]:
    """Keep records whose token overlap clears the WORK-mode floor.

    Records carrying a non-lexical retrieval score (``scoring_mode`` set to
    something other than "lexical") skip the lexical overlap veto (audit
    item 11): a semantic hit must not be erased because its wording differs.
    """
    qset = objective_tokens(objective)
    if not qset:
        return []
    kept: list[Any] = []
    for rec in records:
        scoring_mode = str(
            getattr(rec, "scoring_mode", None)
            or (rec.get("scoring_mode") if isinstance(rec, dict) else None)
            or (
                dict(getattr(rec, "metadata", None) or {}).get("_athena:scoring_mode")
                if hasattr(rec, "metadata")
                else None
            )
            or "lexical"
        )
        if scoring_mode != "lexical":
            kept.append(rec)
            continue
        text = str(
            getattr(rec, "content", None)
            or (rec.get("content") if isinstance(rec, dict) else None)
            or getattr(rec, "summary", None)
            or (rec.get("summary") if isinstance(rec, dict) else None)
            or ""
        )
        tset = objective_tokens(text)
        if not tset:
            continue
        overlap = len(qset & tset) / len(qset)
        if overlap >= WORK_MATCH_FLOOR:
            kept.append(rec)
    return kept
