"""Bounded, model-free intent and task-class classification.

Split out of :mod:`athena.skills.selector` at a real ownership boundary:
the selector ranks skills against a task; this module says what kind of task
it is, using only deterministic token markers.

No model call is involved, deliberately.  Intent labels are *ranking features*
and applicability hints -- they are never execution authority, and
``supported_intents`` stays a ranking signal rather than a hard gate unless a
skill explicitly opts in (audit item 11).
"""

from __future__ import annotations

import re

__all__ = ["classify_intents", "classify_task_class", "tokens"]

TOKEN_RE = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,}")
SKIPWORDS = frozenset(
    {
        "the",
        "a",
        "an",
        "and",
        "or",
        "of",
        "to",
        "for",
        "in",
        "on",
        "at",
        "with",
        "using",
        "please",
        "help",
        "that",
        "this",
        "is",
        "are",
        "be",
    }
)

#: Intent labels and the tokens that imply them.  A skill's declared intents
#: are matched against these.
INTENT_MARKERS = (
    (
        "deployment",
        frozenset(
            {
                "deploy",
                "deployment",
                "deploying",
                "rollout",
                "ship",
                "cluster",
                "kubernetes",
                "service",
            }
        ),
    ),
    (
        "release",
        frozenset({"release", "publish", "artifact", "package", "version", "build", "ship"}),
    ),
    (
        "debugging",
        frozenset({"debug", "bug", "fix", "repair", "error", "failing", "test", "broken"}),
    ),
    (
        "research",
        frozenset({"research", "investigate", "source", "evidence", "compare", "comparison"}),
    ),
    (
        "database",
        frozenset(
            {
                "database",
                "postgres",
                "relational",
                "store",
                "schema",
                "table",
                "migration",
                "upgrade",
            }
        ),
    ),
    (
        "maintenance",
        frozenset({"refactor", "maintain", "migrate", "cleanup", "document", "documentation"}),
    ),
)


#: Ordered task classes; the first class with an overlapping marker wins, so
#: the ordering encodes precedence (deployment before debugging, etc.).
TASK_CLASS_MARKERS = (
    ("deployment", ("deploy", "deployment", "rollout", "cluster", "kubernetes", "service")),
    ("release", ("release", "publish", "artifact", "package", "version")),
    ("debugging", ("debug", "bug", "fix", "repair", "error", "failing", "test")),
    ("research", ("research", "investigate", "source", "evidence", "compare")),
    ("maintenance", ("refactor", "maintain", "migrate", "cleanup", "document")),
)


def tokens(text: str) -> list[str]:
    """Bounded tokenizer shared by every skills classification surface."""
    return [w.lower() for w in TOKEN_RE.findall(text or "") if w.lower() not in SKIPWORDS]


def classify_intents(objective: str) -> frozenset[str]:
    """Classify a task into bounded intent labels without a model call."""
    seen = set(tokens(objective))
    return frozenset(intent for intent, markers in INTENT_MARKERS if seen & frozenset(markers))


def classify_task_class(objective: str) -> str:
    """Return a bounded, deterministic task class for reuse evidence."""
    seen = set(tokens(objective))
    for label, markers in TASK_CLASS_MARKERS:
        if seen & set(markers):
            return label
    return "general"
