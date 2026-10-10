"""Turn-intent classification from an objective.

Split out of :mod:`athena.strategy` at a real ownership boundary: the
strategy module ranks advisory routes over a visible inventory, while this
module decides what kind of turn it is.

Two channels are distinguished and must not be conflated:

* ``channel`` decides whether tools are eligible at all.  Only a turn that is
  self-contained with no observable state suppresses tools; every ambiguous
  turn falls through to the eligible channel, because a workspace question or
  continuation must never be answerable "from nothing".
* ``kind`` is advisory metadata and the expected evidence category at
  termination.  A question about observable state keeps kind RESPONSE while
  still *requiring* evidence -- answering from invented prose must not
  satisfy completion.
"""

from __future__ import annotations

import re

from athena.route_profiles import tokens as _tokens
from athena.strategy_constants import (
    CONTINUATION,
    DEFINITELY_RESPONSE_ONLY,
    EXECUTION,
    EXTERNAL_ACTION,
    MUTATION,
    OBSERVATION,
    RESPONSE,
)
from athena.strategy_types import TurnIntent
from athena.protocol.admission_intent import resolve_admission_intent

__all__ = ["is_explicit_response_turn", "resolve_turn_intent"]


_ACTION_TERMS = frozenset(
    {
        "apply",
        "build",
        "calculate",
        "change",
        "check",
        "compare",
        "compute",
        "create",
        "delete",
        "edit",
        "execute",
        "fix",
        "generate",
        "inspect",
        "list",
        "move",
        "open",
        "patch",
        "read",
        "research",
        "run",
        "search",
        "show",
        "test",
        "update",
        "verify",
        "write",
    }
)

_ACTION_OBJECT_TERMS = frozenset(
    {
        "artifact",
        "artifacts",
        "app",
        "application",
        "branch",
        "command",
        "config",
        "configuration",
        "data",
        "directory",
        "diff",
        "docs",
        "documentation",
        "evidence",
        "file",
        "files",
        "folder",
        "git",
        "issue",
        "job",
        "log",
        "logs",
        "meeting",
        "message",
        "output",
        "path",
        "problem",
        "project",
        "release",
        "report",
        "repo",
        "repository",
        "result",
        "results",
        "source",
        "sources",
        "status",
        "task",
        "tests",
        "workspace",
    }
)

_RESPONSE_FRAME = re.compile(
    r"^\s*(?:how\b|what\b|why\b|explain\b|describe\b|tell me\b|"
    r"show me how\b|could you explain\b)",
    re.IGNORECASE,
)

_RESPONSE_CONDITIONAL = re.compile(r"^\s*what\s+happens?\s+(?:if|when)\b", re.IGNORECASE)

_COMPARE_RESPONSE = re.compile(r"^\s*compare\b.+\band\b", re.IGNORECASE)

_IMPERATIVE_FRAME = re.compile(
    r"^\s*(?:do|perform|build|fix|inspect|read|open|show|list|run|execute|"
    r"test|check|research|search|create|write|generate|delete|edit|patch|"
    r"change|update|apply|move|save|set|compose|schedule|send|commit|"
    r"refactor|repair)\b",
    re.IGNORECASE,
)

_IMPERATIVE_OVERRIDE = re.compile(
    r"\b(?:and do it|do that now|make the change|run it|"
    r"inspect (?:the )?actual repo|open (?:the )?file)\b",
    re.IGNORECASE,
)

_PERSISTENT_TARGET = re.compile(
    r"(?:\b(?:save|persist|overwrite|delete|remove|edit|patch|update|fix|"
    r"repair|write|create|make|change|modify|open|inspect|read|show|list|run|test|"
    r"execute|research|schedule|send|deploy)\b[^\n]{0,180}"
    r"(?:[A-Za-z0-9_.-]+\.(?:py|js|ts|tsx|jsx|rs|go|md|txt|json|yaml|yml|toml|csv|sh)|"
    r"\b(?:file|files|folder|directory|repo|repository|workspace|branch|diff|"
    r"tests?|app|application|project|artifact|report|job|meeting|message|email|"
    r"issue|release|database|record|table|config|configuration|path)\b))",
    re.IGNORECASE,
)

_WORKSPACE_STRONG_TERMS = frozenset(
    {
        "repo",
        "repository",
        "codebase",
        "workspace",
        "code",
        "log",
        "logs",
        "traceback",
        "stacktrace",
        "pytest",
        "readme",
        "changelog",
        "linter",
        "git",
        "diff",
        "commit",
        "branch",
        "coverage",
        "docs",
    }
)

_WORKSPACE_WEAK_TERMS = frozenset(
    {
        "file",
        "files",
        "folder",
        "directory",
        "test",
        "tests",
        "config",
        "configuration",
        "schema",
        "database",
        "build",
        "error",
        "errors",
        "crash",
        "crashed",
        "stack",
        "output",
        "assert",
        "assertion",
        "environment",
        "dependency",
        "dependencies",
        "package",
        "packages",
        "spec",
        "project",
        "setup",
    }
)

_WORKSPACE_TERMS = _WORKSPACE_STRONG_TERMS | _WORKSPACE_WEAK_TERMS

_SESSION_PAST_TERMS = frozenset(
    {
        "last",  # "what did we use last time?"
        "previous",
        "previously",
        "earlier",
        "before",
        "yesterday",
    }
)

_REFERENTIAL_CONSTRUCTION = re.compile(
    r"\b(?:this|that|these|those|the\s+current|my|our|your)\b[^.?!]{0,40}?"
    r"\b(?:file|files|folder|directory|test|tests|config|configuration|schema|"
    r"database|build|error|errors|stack|output|environment|project|setup|"
    r"repo|repository|workspace|code|function|functions|method|methods|"
    r"module|modules|class|classes|library|libraries|package|packages)\b",
    re.IGNORECASE,
)

_CONTINUATION_TERMS = frozenset(
    {
        "continue",
        "again",
        "retry",
        "proceed",
        "it",
        "that",
        "them",
        "those",
        "this",
        "these",
        "same",
        "first",
        "second",
        "last",
        "previous",
        "other",
        "another",
        "both",
    }
)

_PROCESS_CONTINUATIONS = frozenset({"continue", "keep", "going", "proceed", "resume"})

_CONTINUATION_PHRASES = (
    "go ahead",
    "do it",
    "do that",
    "do so",
    "go on",
    "keep going",
    "carry on",
    "try again",
    "sounds good",
    "yes",
    "yeah",
    "yep",
    "ok",
    "okay",
    "sure",
    "please do",
    "commit it",
    "commit that",
    "run it",
    "fix it",
    "test it",
    "ship it",
    "use it",
    "same thing",
    "same setup",
    "as before",
    "as usual",
    "the way we",
    "that one",
    "first one",
    "second one",
)

# Mutation verbs shared with the work-class classifier's _MUTATION_PATTERNS.
# A verb that makes WorkClass.of() say "this mutates source" must make
# resolve_turn_intent() say "this is a mutation turn" -- otherwise a task
# admitted as complex_coding can carry a RESPONSE intent and lose its
# causal evidence obligation at termination.
_MUTATION_TERMS = frozenset(
    {
        "implement",
        "add",
        "build",
        "create",
        "introduce",
        "migrate",
        "upgrade",
        "integrate",
        "redesign",
        "rewrite",
        "refactor",
        "fix",
        "repair",
        "correct",
        "update",
        "rename",
        "adjust",
        "change",
        "edit",
        "patch",
        "write",
        "remove",
        "delete",
        "cleanup",
        "save",
        "persist",
        "apply",
        "make",
        "move",
        "set",
        "compose",
        "commit",
    }
)

_TARGET_TERMS = frozenset(
    {
        "artifact",
        "artifacts",
        "app",
        "application",
        "branch",
        "command",
        "config",
        "configuration",
        "data",
        "directory",
        "diff",
        "docs",
        "documentation",
        "file",
        "files",
        "folder",
        "git",
        "issue",
        "job",
        "log",
        "logs",
        "meeting",
        "message",
        "output",
        "path",
        "problem",
        "project",
        "release",
        "report",
        "repo",
        "repository",
        "result",
        "results",
        "source",
        "sources",
        "status",
        "task",
        "test",
        "tests",
        "workspace",
        "workflow",
        "pipeline",
        "database",
        "record",
        "table",
        "email",
        "evidence",
        # Code-unit nouns: a referential construction naming one ("this
        # function", "that method") points at observable source state.
        "function",
        "functions",
        "method",
        "methods",
        "module",
        "modules",
        "class",
        "classes",
        "library",
        "libraries",
        "package",
        "packages",
    }
)


def resolve_turn_intent(objective: str) -> TurnIntent:
    raw = str(objective or "").strip()
    text = raw.casefold()
    terms = set(_tokens(text))

    # ---- Definite response-only channel ------------------------------ #
    # Only turns that are self-contained *without* any observable state keep
    # tools suppressed.  Everything ambiguous falls through to the eligible
    # channel — workspace questions and continuation language must never be
    # answerable "from nothing".
    if _is_definitely_response_only(raw, text, terms):
        return TurnIntent(
            RESPONSE,
            False,
            "self-contained conversational response; no observable target named",
            channel=DEFINITELY_RESPONSE_ONLY,
        )

    # ---- Advisory fine-grained classification ------------------------ #
    # This branch order is unchanged in spirit: it still produces the typed
    # OBSERVATION / EXECUTION / MUTATION / EXTERNAL_ACTION kinds used as
    # advisory metadata and as the expected evidence category at termination.
    # It no longer gates tool eligibility — that is the narrow channel above.
    # Fixture/label-like identifiers are not commands by themselves.
    if re.fullmatch(r"[A-Z0-9][A-Z0-9_ -]*", raw) and "_" in raw:
        return TurnIntent(
            RESPONSE,
            False,
            "identifier-like prompt without an action frame",
        )
    if _IMPERATIVE_OVERRIDE.search(text):
        return _intent_from_action_terms(terms, target=True)
    if (
        _RESPONSE_FRAME.search(raw)
        or _RESPONSE_CONDITIONAL.search(raw)
        or _COMPARE_RESPONSE.search(raw)
    ):
        # Two separate questions (P0): may the turn use tools, and does an
        # honest answer require observed evidence? A question framed about
        # observable workspace state ("what changed in this repo?") keeps
        # its advisory RESPONSE kind but REQUIRES evidence — answering from
        # invented prose must not satisfy completion. Hypotheticals ("what
        # happens if…") are knowledge questions and stay response-only.
        if _HYPOTHETICAL.search(raw) or not _names_observable_state(raw, terms):
            return TurnIntent(RESPONSE, False, "explanatory or interrogative response frame")
        return TurnIntent(
            RESPONSE,
            True,
            "question about observable workspace state; answering honestly requires evidence",
        )

    creative = terms & {"poem", "poetry", "story", "haiku", "names", "name", "joke", "slogan"}
    if (
        creative
        and terms & {"create", "generate", "write", "make"}
        and not terms
        & {"file", "files", "save", "persist", "repo", "repository", "workspace", "artifact"}
    ):
        return TurnIntent(RESPONSE, False, "creative generation is a response artifact")

    target = bool(_PERSISTENT_TARGET.search(raw) or terms & _TARGET_TERMS)
    if terms & {"run", "execute", "exec", "pytest", "test", "tests"} and not terms & {
        "fix",
        "edit",
        "patch",
        "write",
        "create",
        "delete",
        "change",
        "modify",
        "update",
    }:
        # A question such as "what happens when I run pytest?" was handled by
        # the response frame above; bare imperatives are execution requests.
        return TurnIntent(EXECUTION, True, "explicit execution/test frame")
    if terms & {"send", "schedule", "notify", "email", "deploy", "publish"} and target:
        return TurnIntent(EXTERNAL_ACTION, True, "explicit external side-effect frame")
    # One canonical admission intent authority (F1): effect negation,
    # scoped targets, and instruction framing are parsed once; both
    # work class and turn intent consume the same result.
    admission = resolve_admission_intent(objective)
    if admission.mutation_authorized and target:
        return TurnIntent(MUTATION, True, "explicit persistent mutation frame")
    # One canonical observation-frame authority: when admission already proved
    # the turn is an explicit observation *with an observable target* and no
    # mutation authorization, the advisory kind must agree instead of falling
    # through to RESPONSE. A bare "check" without a target remains
    # conversational and does not manufacture an observation obligation.
    if (
        admission.observation_requested
        and not admission.mutation_authorized
        and _names_observable_state(raw, terms)
    ):
        return TurnIntent(OBSERVATION, True, "explicit observation frame without mutation")
    if "set" in terms and "then" in terms:
        if terms & {"read", "inspect", "show", "check"}:
            return TurnIntent(EXECUTION, True, "sequenced state execution frame")
        return TurnIntent(MUTATION, True, "sequenced state mutation frame")
    if (
        terms
        & {
            "read",
            "inspect",
            "open",
            "show",
            "list",
            "check",
            "view",
            "research",
            "search",
            "compare",
        }
        and target
    ):
        return TurnIntent(OBSERVATION, True, "explicit observation frame")

    if _IMPERATIVE_FRAME.search(raw):
        if terms & _MUTATION_TERMS and admission.mutation_authorized:
            return TurnIntent(MUTATION, True, "imperative mutation frame")
        if terms & {"run", "execute", "exec", "pytest", "test", "tests"}:
            return TurnIntent(EXECUTION, True, "imperative execution frame")
        return TurnIntent(OBSERVATION, True, "imperative observation frame")

    # A referential continuation ("go ahead", "yes, do that") is
    # tool-eligible by construction, but it names no typed evidence category
    # of its own — the expected category is resolved against actual work
    # evidence at termination instead of from this sentence.
    if _is_continuation(text, terms):
        return TurnIntent(
            CONTINUATION,
            True,
            "referential continuation; expected work resolves against observed evidence",
        )

    # A turn that names observable state is evidence-bearing even when no
    # action frame matched ("look at the logs and tell me why it crashed"):
    # the advisory kind stays RESPONSE but completion requires observation.
    if _names_observable_state(raw, terms):
        return TurnIntent(
            RESPONSE,
            True,
            "turn refers to observable workspace state; evidence required",
        )

    # Creative and computational generation is normally answered in the
    # response channel. It becomes observable work only when a persistent
    # target was named (for example, "generate report.md").
    return TurnIntent(RESPONSE, False, "no persistent or external target")


def is_explicit_response_turn(objective: str) -> bool:
    """Return whether the turn is *definitely* a self-contained response.

    This is the narrow authority boundary: greetings, thanks, small talk and
    other self-contained conversation can suppress the tool surface.  Any
    turn that references workspace state, prior work, or a continuation stays
    tool-eligible — surface grammar like a leading "what" or "why" is never
    authority on its own.
    """
    return resolve_turn_intent(objective).channel == DEFINITELY_RESPONSE_ONLY


def _names_observable_state(raw: str, terms: set[str]) -> bool:
    """Whether a turn refers to observable workspace/environment state.

    Shared by the tool-eligibility channel and the evidence-requirement
    classifier so the two boundaries cannot drift apart: a turn this
    predicate flags is both tool-eligible AND required to ground its answer
    in observed evidence. Strong environment vocabulary always refers to
    observable state; generic targets and weak workspace words count only
    inside a referential construction ("this file", "my config").
    """
    if _PERSISTENT_TARGET.search(raw) and _REFERENTIAL_CONSTRUCTION.search(raw):
        return True
    if terms & _WORKSPACE_STRONG_TERMS:
        return True
    if _REFERENTIAL_CONSTRUCTION.search(raw) and terms & (_TARGET_TERMS | _WORKSPACE_WEAK_TERMS):
        return True
    if terms & _SESSION_PAST_TERMS:
        return True
    return False


def _is_definitely_response_only(raw: str, text: str, terms: set[str]) -> bool:
    """Decide the narrow channel: definitely response-only, or eligible.

    A turn qualifies only when it (a) carries conversational framing, and
    (b) names no observable target, no continuation, and no workspace state.
    Questions about files, repos, logs, tests, or prior turns stay eligible.
    """
    conversational = bool(
        _RESPONSE_FRAME.search(raw)
        or _RESPONSE_CONDITIONAL.search(raw)
        or _COMPARE_RESPONSE.search(raw)
        or _QUESTION_FRAME.search(raw)
        or terms
        & {
            "hi",
            "hello",
            "hey",
            "thanks",
            "thank",
            "goodbye",
            "bye",
            "joke",
            "poem",
            "poetry",
            "story",
            "haiku",
            "recursion",
        }
        or _SMALL_TALK.search(text)
    )
    if not conversational:
        return False
    # A hypothetical conditional asks what *would* happen; it is answered
    # from knowledge, not from observable state, whatever it mentions.
    if _HYPOTHETICAL.search(raw):
        return True
    if _names_observable_state(raw, terms):
        return False
    # Any continuation vocabulary ("last time", "previous", "again") keeps
    # the turn referential to prior conversation or work, never response-only.
    if terms & _CONTINUATION_TERMS:
        return False
    if _is_continuation(text, terms):
        return False
    # "Could you take a look at the code?" / "Can you help me debug this
    # repository?" carry request framing that targets observable state.
    if _REQUEST_HELP.search(raw):
        return False
    return True


def _is_continuation(text: str, terms: set[str]) -> bool:
    """Detect referential continuation language ("go ahead", "then commit it")."""
    normalized = " " + " ".join(_tokens(text)) + " "
    for phrase in _CONTINUATION_PHRASES:
        if f" {phrase} " in normalized:
            return True
    # A bare process continuation ("continue", "keep going") directs the
    # agent to resume work; it is never answerable from nothing.
    if terms and terms <= _PROCESS_CONTINUATIONS:
        return True
    # Bare affirmation plus any verb-ish token ("yes, patch", "sure apply").
    if terms & {"yes", "yeah", "yep", "ok", "okay", "sure", "please"} and len(terms) > 1:
        return True
    return False


_SMALL_TALK = re.compile(
    r"^\s*(?:how(?:'s| is| are)\s+you\b|what'?s\s+up\b|good\s+(?:morning|afternoon|evening)\b|"
    r"tell\s+me\s+a\s+(?:joke|story|poem)\b|who\s+are\s+you\b|what\s+are\s+you\b)",
    re.IGNORECASE,
)

_HYPOTHETICAL = re.compile(
    r"^\s*what\s+(?:would|will|happens?\s+(?:if|when))",
    re.IGNORECASE,
)

_QUESTION_FRAME = re.compile(
    r"^\s*(?:who|when|where)\b",
    re.IGNORECASE,
)

_REQUEST_HELP = re.compile(
    r"\b(?:take a look|look at|check out|help me|debug|inspect|review|examine)\b",
    re.IGNORECASE,
)


def _intent_from_action_terms(terms: set[str], *, target: bool) -> TurnIntent:
    if terms & {"run", "execute", "exec", "pytest", "test", "tests"}:
        return TurnIntent(EXECUTION, True, "imperative execution override")
    if terms & {"send", "schedule", "notify", "email", "deploy", "publish"}:
        return TurnIntent(EXTERNAL_ACTION, True, "imperative external-action override")
    if target or terms & {
        "fix",
        "edit",
        "patch",
        "write",
        "create",
        "delete",
        "change",
        "make",
        "set",
        "compose",
    }:
        return TurnIntent(MUTATION, True, "imperative mutation override")
    return TurnIntent(OBSERVATION, True, "imperative observation override")
