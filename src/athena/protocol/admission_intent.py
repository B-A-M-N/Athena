"""Canonical admission intent interpretation.

One authority answers "does this text authorize persistent mutation?" for
both work classification and turn intent (F1).  Independent lexical parsers
must not answer this question separately because they drift apart: an audit
request containing "code-edit instructions" and "make no edits" was
previously classified as mutation + complex coding despite the explicit
negative constraint.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

__all__ = ["ADMISSION_INTENT_VERSION", "AdmissionIntent", "resolve_admission_intent"]

#: Bump when admission interpretation semantics change.  A persisted task
#: recorded under an older version may be corrected down when the newer
#: authority proves the old classification was a false positive AND no
#: effect-bearing receipts exist.  Once real effects have happened, the
#: monotonic rule wins.
ADMISSION_INTENT_VERSION = 2


# Mutation verbs shared with work classification and turn intent.
_MUTATION_VERBS = frozenset({
    "implement", "add", "build", "create", "introduce", "migrate", "upgrade",
    "integrate", "redesign", "rewrite", "refactor", "fix", "repair",
    "correct", "update", "rename", "adjust", "change", "edit", "patch",
    "write", "remove", "delete", "cleanup", "save", "persist", "apply",
    "make", "move", "set", "compose", "commit",
})

# Global negation: suppresses all mutation for the turn.
_NEGATION_GLOBAL = re.compile(
    r"\b(?:make\s+(?:no|zero)\s+(?:edits?|changes?|modifications?|mutations?)|"
    r"\bno\s+(?:edits?|changes?|modifications?|mutations?)\b|"
    r"\bread[- ]?only\b|"
    r"without\s+(?:editing|modifying|changing|writing|making\s+(?:any\s+)?(?:edits?|changes?))|"
    r"(?:do\s+not|don'?t)\s+(?:edit|modify|change|fix|write|delete|remove|create|make|alter|touch)"
    r"\s+(?:anything|anything\s+else|any\s+files?|any\s+code|the\s+(?:repo(?:sitory)?|code|codebase|project)))",
    re.IGNORECASE,
)

# Scoped negation: suppresses mutation for a specific target.
# "do not edit README" → suppresses mutation for README but not for other files.
_NEGATION_SCOPED = re.compile(
    r"(?:do\s+not|don'?t)\s+(?:edit|modify|change|fix|write|delete|remove|create|make|alter|touch)\b"
    r"[^\n.!?;]{0,180}?"
    r"((?:[A-Za-z0-9_.\-/]+\.[A-Za-z0-9]{1,8})|"
    r"\b(?:README|docs?|documentation|file|files|folder|directory|module|"
    r"package|tests?|config(?:uration)?|settings?)\b)",
    re.IGNORECASE,
)

# Quoted text: mutation verbs inside quotes are content, not directives.
_QUOTED_TEXT = re.compile(r"['\"\u201c\u2018]([^'\u201d\u2019]*)['\"\u201d\u2019]")

# Persistent target: a file path or a named workspace artifact.
_PERSISTENT_TARGET = re.compile(
    r"(?:[A-Za-z0-9_.\-/]+\.[A-Za-z0-9]{1,8})|"
    r"\b(?:repo(?:sitory)?|codebase|project|workspace|code|source(?:s)?|"
    r"file(?:s)?|folder|directory|module(?:s)?|package(?:s)?|test(?:s)?|"
    r"config(?:uration)?|schema|database|branch|commit|diff|artifacts?)\b",
    re.IGNORECASE,
)

_CLAUSE_SPLIT = re.compile(r"[.!?;\n]+")

# Adjective/nominal uses of mutation verbs that don't authorize effects.
# "code-edit instructions" — edit is a compound modifier, not a verb.
_MUTATION_NOMINAL = re.compile(
    r"\b(?:code[- ]|file[- ]|text[- ]|data[- ]|model[- ]|source[- ])"
    r"edit(?:s|ing)?\b",
    re.IGNORECASE,
)

# Instruction/content framing: the clause is about *providing* something,
# not *performing* it.  "provide detailed code-edit instructions" is
# observation; "fix src/parser.py" is mutation.
_INSTRUCTION_FRAME = re.compile(
    r"\b(?:provide|give|describe|explain|document|write\s+up|list)\b"
    r"[^\n.!?;]{0,100}\b(?:instructions?|guidance|directions?|advice|"
    r"steps|recommendations?|suggestions?|details?|explanation)\b",
    re.IGNORECASE,
)

# Observation frame: the clause asks to inspect/read/audit/list/report.
_OBSERVATION_FRAME = re.compile(
    r"\b(?:audit|inspect|review|read|examine|analyze|check|verify|list|"
    r"show|report|observe|look\s+at|examine|catalog|inventory|compare)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class AdmissionIntent:
    """One canonical effect-intent interpretation of the objective text."""

    mutation_authorized: bool
    negation_targets: frozenset[str]
    has_global_negation: bool
    observation_requested: bool
    version: int = ADMISSION_INTENT_VERSION


def resolve_admission_intent(objective: str) -> AdmissionIntent:
    """Parse the objective once; both classifiers consume this result."""
    raw = str(objective or "").strip()
    if not raw:
        return AdmissionIntent(
            mutation_authorized=False,
            negation_targets=frozenset(),
            has_global_negation=False,
            observation_requested=False,
            version=ADMISSION_INTENT_VERSION,
        )
    clauses = [c.strip() for c in _CLAUSE_SPLIT.split(raw) if c.strip()]

    # Quoted content is never a directive for effects.
    clean = _QUOTED_TEXT.sub(" ", raw)

    negation_targets: set[str] = set()
    # Negation is clause-scoped first. A clause that names an explicit object
    # ("make no edits to README") is a target restriction, not a global
    # prohibition; only whole-effect-domain clauses ("make no edits",
    # "read-only", "do not change anything") suppress mutation globally.
    def _clause_is_global_negation(clause: str) -> bool:
        clause_clean = _QUOTED_TEXT.sub(" ", clause).casefold()
        if not _NEGATION_GLOBAL.search(clause_clean):
            return False
        # A clause with a scoped target restriction names a bounded object.
        if _NEGATION_SCOPED.search(clause_clean):
            return False
        # "without editing" and "read-only" have no explicit target: they
        # name the whole effect domain. "do not modify the code" and
        # "make no changes to the repository" name the whole workspace.
        if not _PERSISTENT_TARGET.search(clause_clean):
            return True
        return bool(re.search(
            r"\b(?:anything|anything\s+else|any\s+files?|any\s+code|"
            r"the\s+(?:repo(?:sitory)?|code|codebase|project)|"
            r"(?:to\s+)?(?:the\s+)?(?:repo(?:sitory)?|code|codebase|project))\b",
            clause_clean,
        ))

    has_global_negation = any(_clause_is_global_negation(clause) for clause in clauses)
    if has_global_negation:
        # Collect scoped targets as well so later asymmetric clauses remain
        # available to target-specific authorization reasoning.
        scoped = _NEGATION_SCOPED.findall(clean)
        if scoped:
            negation_targets.update(str(t).casefold() for t in scoped)

    mutation_authorized = False
    observation_requested = False
    for clause in clauses:
        clause_clean = _QUOTED_TEXT.sub(" ", clause).casefold()
        terms = set(re.findall(r"[a-zA-Z0-9_-]+", clause_clean))
        # Strip nominal uses from terms.
        if _MUTATION_NOMINAL.search(clause_clean):
            terms -= {"edit", "edits", "editing"}
        mutation_verbs = terms & _MUTATION_VERBS
        if _INSTRUCTION_FRAME.search(clause_clean):
            observation_requested = True
            continue
        if _OBSERVATION_FRAME.search(clause_clean) and not mutation_verbs:
            observation_requested = True
            continue
        if mutation_verbs:
            if has_global_negation:
                # A global negation suppresses mutation for this turn,
                # even when a target is present.  "make no edits" wins.
                observation_requested = True
                continue
            # A clause with an explicit negated object is a target
            # restriction, not a global mutation prohibition.
            scoped_match = _NEGATION_SCOPED.search(clause_clean)
            if scoped_match:
                negation_targets.add(scoped_match.group(1).casefold())
                observation_requested = True
                continue
            mutation_authorized = True

    return AdmissionIntent(
        mutation_authorized=mutation_authorized,
        negation_targets=frozenset(negation_targets),
        has_global_negation=has_global_negation,
        observation_requested=observation_requested,
        version=ADMISSION_INTENT_VERSION,
    )
