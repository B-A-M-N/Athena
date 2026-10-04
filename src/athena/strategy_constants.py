"""Shared, implementation-independent labels for turn and strategy semantics.

Split out of :mod:`athena.strategy` so the turn-intent classifier and the
route catalog can both depend on these labels without importing each other or
the strategy module that composes them.

These are stable vocabulary, not policy: the kernel remains the sole action
authority and the strategy module remains the only advisory router.
"""

from __future__ import annotations

__all__ = [
    "ACT",
    "CONTINUATION",
    "DEFINITELY_RESPONSE_ONLY",
    "DIRECT_EXECUTION",
    "DISCOVER",
    "EXECUTION",
    "EXTERNAL_ACTION",
    "GAP",
    "MAY_REQUIRE_OBSERVATION_OR_ACTION",
    "MISSING_AFFORDANCE",
    "MUTATION",
    "OBSERVABLE_WORK_REQUIRED",
    "OBSERVATION",
    "PERSISTENT_MUTATION",
    "RESPOND",
    "RESPONSE",
    "RESPONSE_ONLY",
    "SPECULATIVE_CHANGE",
]

RESPONSE_ONLY = "response_only"
OBSERVABLE_WORK_REQUIRED = "observable_work_required"
RESPONSE = "response"
OBSERVATION = "observation"
EXECUTION = "execution"
MUTATION = "mutation"
EXTERNAL_ACTION = "external_action"
# A referential continuation ("go ahead", "then commit it") cannot be typed
# into one evidence category from its own text; at termination any real
# non-control work evidence satisfies it.
CONTINUATION = "continuation"
RESPOND = "respond"
ACT = "act"
DISCOVER = "discover"
GAP = "gap"

# Route admission is based on the task's observed requirements, not on the
# number of powerful affordances that happen to be registered. These labels
# remain advisory; the kernel is still the sole action authority.
DIRECT_EXECUTION = "direct_execution"
PERSISTENT_MUTATION = "persistent_mutation"
SPECULATIVE_CHANGE = "speculative_change"
MISSING_AFFORDANCE = "missing_affordance"

# The deterministic pre-model layer answers one narrow question: "is this
# turn *definitely* a self-contained response-only exchange?"  Anything
# ambiguous — questions about current state, files, code, logs, previous
# work, or referential continuations — stays tool-eligible and the model
# decides among the visible capabilities.
DEFINITELY_RESPONSE_ONLY = "definitely_response_only"
MAY_REQUIRE_OBSERVATION_OR_ACTION = "may_require_observation_or_action"
