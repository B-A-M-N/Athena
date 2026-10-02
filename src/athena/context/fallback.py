"""Fallback bundle mapping for action-shaped memory misses."""

from __future__ import annotations

from athena.context.scoring import DEFAULT_FALLBACK_BUNDLE as _DEFAULT_FALLBACK_BUNDLE
from athena.context.scoring import objective_tokens


def fallback_bundle_ids(objective: str) -> tuple[str, ...]:
    """Map an action-shaped miss to the smallest foundational capability set."""
    tokens = objective_tokens(objective)
    if tokens & {
        "debug",
        "fix",
        "failing",
        "failure",
        "broken",
        "crash",
        "crashed",
        "error",
        "errors",
        "bug",
        "regression",
        "test",
        "tests",
        "pytest",
        "lint",
        "traceback",
        "stack",
        "trace",
    }:
        return ("fs", "execute", "diagnostics", "git", "capabilities")
    if tokens & {
        "commit",
        "branch",
        "merge",
        "rebase",
        "push",
        "pull",
        "git",
        "changelog",
        "blame",
        "revert",
        "tag",
        "stash",
    }:
        return ("git", "fs", "capabilities")
    if tokens & {
        "remember",
        "recall",
        "earlier",
        "previous",
        "before",
        "preference",
        "favorite",
        "memory",
        "last",
        "decided",
        "chose",
        "said",
        "discussed",
    }:
        return ("memory", "session_search", "capabilities")
    if tokens & {
        "research",
        "investigate",
        "evidence",
        "source",
        "sources",
        "latest",
        "release",
        "protocol",
        "study",
        "compare",
        "survey",
    }:
        return ("research", "capabilities")
    if tokens & {
        "terminal",
        "session",
        "pty",
        "watch",
        "stream",
        "long-running",
        "background",
        "process",
        "daemon",
        "server",
        "serve",
    }:
        return ("execute", "terminal_session", "process", "capabilities")
    return _DEFAULT_FALLBACK_BUNDLE


DEFAULT_FALLBACK_BUNDLE = _DEFAULT_FALLBACK_BUNDLE
