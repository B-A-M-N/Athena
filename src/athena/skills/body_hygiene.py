"""Injection-hygiene checks for untrusted ``SKILL.md`` body content.

Split out of :class:`~athena.skills.validator.SkillValidator` at a real
ownership boundary: the validator enforces the portable front-matter
contract; this module enforces what the body may claim (BHV-106).

The policy is deliberately asymmetric, because a skill is *guidance*, never an
executable payload:

* **forbidden patterns are hard errors.** An instruction body that claims to
  ``eval``, ``exec``, ``os.system``, ``subprocess``, pipe a download into a
  shell, and so on is asserting executable authority it does not have.
* **warning patterns are advisory.** Ordinary legitimate prose legitimately
  mentions "shell", "run", "install", or "sudo" while explaining something,
  so a keyword hit alone must not reject a useful skill.
"""

from __future__ import annotations

import re

__all__ = ["MAX_BODY_CHARS", "check_body_hygiene", "check_description_length"]

#: Bound on a skill body so one instruction bundle cannot dominate a context.
MAX_BODY_CHARS = 200_000

#: Bound past which a description is flagged as unusually long.
MAX_DESCRIPTION_CHARS = 2000

#: Hard errors: claims of executable authority a skill must never assert.
_FORBIDDEN_RE = re.compile(
    r"(?i)\beval\s*\(|\bexec\s*\(|\bos\.system\s*\(|"
    r"\b__import__\s*\(|\bpickle\.loads?\s*\(|"
    r"\bsubprocess\.(?:run|call|Popen|check_call|check_output)\s*\(|"
    r"\b(?:curl|wget|git\s+clone)\s+[^\s]+\s*\|?\s*(?:bash|sh)\b"
)

#: Advisory only: legitimate prose may mention these while explaining.
_WARNING_RE = re.compile(
    r"(?i)\b(?:shell|bash|execute|run|fetch|download|install|"
    r"sudo|root|curl|wget)\b"
)


def check_body_hygiene(body: str) -> tuple[list[str], list[str]]:
    """Return ``(errors, warnings)`` for one skill body."""
    errors: list[str] = []
    warnings: list[str] = []
    if not body:
        return errors, warnings
    if len(body) > MAX_BODY_CHARS:
        errors.append("body exceeds maximum size (200k chars)")
    if _FORBIDDEN_RE.search(body):
        errors.append(
            "body contains executable-claim patterns; skills are "
            "instructions-only and must not claim eval/exec/subprocess authority"
        )
    if _WARNING_RE.search(body):
        warnings.append(
            "body references execution/shell concepts; ensure instructions-only framing"
        )
    return errors, warnings


def check_description_length(description: str) -> list[str]:
    """Return warnings for an unusually long description."""
    if description and len(description) > MAX_DESCRIPTION_CHARS:
        return ["description is unusually long"]
    return []
