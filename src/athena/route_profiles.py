"""Advisory route catalog and evidence scoring over a visible inventory.

Split out of :mod:`athena.strategy` at a real ownership boundary: the
strategy module decides *whether* work is required; this module ranks the
advisory routes that the visible affordance surface can support.

Two properties are load-bearing and are the reason this is not a keyword
ranker:

* **The objective cannot summon a route.** Objective text is only ever
  compared against the descriptions of affordances that are *already
  visible*, and only as a weak tie-breaker. A keyword must never manufacture
  a missing primitive or promote an advanced route (P1-24).
* **Identity is a weak prior.** A longer list of familiar substrings must not
  win a route; the score has to be earned from declared tags, effects, and
  readiness proof.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Any

__all__ = [
    "ROUTE_PROFILES",
    "RouteScore",
    "matches_identifier",
    "route_admissible",
    "route_kind_for",
    "score_route",
    "select_route_profile",
    "tokens",
]

#: Advisory route catalog, strongest intent first.  ``priority`` breaks ties
#: toward the simplest sufficient route.
ROUTE_PROFILES: tuple[Mapping[str, Any], ...] = (
    {
        "route": "fusion",
        "preferred": ("fusion", "workflow", "fs", "execute"),
        "tags": {"fusion", "shadow", "experiment"},
        "effects": {"execute", "write_local"},
        "rationale": "Bounded speculative work should be proven in a shadow before commit.",
    },
    {
        "route": "evidence_acquisition",
        "preferred": ("research", "workflow", "artifacts"),
        "tags": {"research", "evidence", "sources"},
        "effects": {"read_local", "network_read"},
        "rationale": "Sourced work needs bounded acquisition and explicit gap handling.",
    },
    {
        "route": "synthesize",
        "preferred": ("synthesis", "scratch", "workflow"),
        "tags": {"synthesis", "generated", "tool"},
        "effects": {"execute", "write_local"},
        "rationale": "Reusable behavior should be validated task-locally before promotion.",
    },
    {
        "route": "compose",
        "preferred": ("workflow", "execute", "fs"),
        "tags": {"workflow", "pipeline", "compose"},
        "effects": {"execute", "write_local"},
        "rationale": "Ordered work should use a bounded workflow when one exists.",
    },
    {
        "route": "direct",
        "preferred": ("capabilities", "execute", "fs", "workflow", "scratch", "synthesis"),
        "tags": {"primitive", "native"},
        "effects": {"execute", "read_local"},
        "priority": 1,
        "rationale": (
            "Start with the smallest visible primitive; compose or build only when it is insufficient."
        ),
    },
)

#: Objective terms that may admit an advanced route.  These gate *admission*
#: only; they never add evidence score on their own.
_ROUTE_INTENT_TERMS: Mapping[str, frozenset[str]] = {
    "evidence_acquisition": frozenset({"evidence", "investigate", "research", "source", "sources"}),
    "synthesize": frozenset(
        {"affordance", "capability", "generate", "generated", "synthesis", "tool", "utility"}
    ),
    "compose": frozenset({"compose", "pipeline", "sequence", "steps", "workflow"}),
}


def tokens(value: str) -> tuple[str, ...]:
    """Bounded tokenizer used for description comparison only."""
    return tuple(re.findall(r"[a-z0-9]+", value.casefold()))


def matches_identifier(identifier: str, preferred: str) -> bool:
    """Whether a visible identifier satisfies a route preference."""
    return identifier == preferred or identifier.startswith(preferred + ".")


def route_kind_for(route: str) -> str:
    """The operator-visible kind for one advisory route."""
    return {
        "direct": "existing_primitive",
        "compose": "workflow_composition",
        "synthesize": "generated_capability",
        "evidence_acquisition": "research_evidence",
        "fusion": "fusion_shadow",
    }.get(route, "affordance_gap")


def route_admissible(
    route: str,
    work_requirement: str,
    terms: frozenset[str],
    *,
    speculative_change: str,
    observation: str,
) -> bool:
    """Prevent inventory size from admitting an unrelated advanced route."""
    if route == "fusion":
        return work_requirement == speculative_change
    if route == "evidence_acquisition":
        return work_requirement == observation or bool(
            terms & _ROUTE_INTENT_TERMS["evidence_acquisition"]
        )
    if route == "synthesize":
        return bool(terms & _ROUTE_INTENT_TERMS["synthesize"])
    if route == "compose":
        return bool(terms & _ROUTE_INTENT_TERMS["compose"])
    return True


class RouteScore:
    """The ranking result for one advisory route profile."""

    __slots__ = ("evidence", "priority", "route")

    def __init__(self, route: str, evidence: int, priority: int) -> None:
        self.route = route
        self.evidence = evidence
        self.priority = priority

    @property
    def admissible(self) -> bool:
        return self.evidence >= 0

    def sort_key(self) -> tuple[int, int, int, str]:
        """Strongest evidence first; ties break to the simpler route."""
        return (self.evidence, self.evidence, self.priority, self.route)


def _affordance_evidence(
    profile: Mapping[str, Any],
    affordances: Iterable[Any],
    terms: frozenset[str],
) -> int:
    """Evidence one profile earns across the visible affordance inventory."""
    preferred_ids = tuple(profile["preferred"])
    profile_tags = set(profile["tags"])
    profile_effects = set(profile["effects"])
    evidence = 0
    for item in affordances:
        id_match = next(
            (
                index
                for index, preferred in enumerate(preferred_ids)
                if matches_identifier(item.id, preferred)
            ),
            None,
        )
        tag_match = bool(set(item.tags) & profile_tags)
        effect_match = bool(set(item.effects) & profile_effects)
        description_match = bool(terms & set(tokens(item.description)))
        if id_match is not None:
            # Identity is useful evidence, but only a weak prior.  A route
            # must earn its score from the declared affordance surface,
            # effects, tags, and proof rather than winning by a longer list of
            # familiar substrings.
            evidence += 2 if id_match == 0 else 1
        if tag_match:
            evidence += 3
        if effect_match:
            evidence += 1 if item.available else 0
        if description_match and (id_match is not None or tag_match):
            evidence += 1
        if item.available and (
            item.proof.get("all_passed") is True
            or item.proof.get("validation_state") in {"VALIDATED", "PROMOTED"}
        ):
            evidence += 1
    return evidence


def score_route(
    profile: Mapping[str, Any],
    affordances: Iterable[Any],
    *,
    work_requirement: str,
    terms: frozenset[str],
    speculative_change: str,
    observation: str,
) -> RouteScore:
    """Score one route profile against the visible inventory.

    The objective is used only to check the descriptions of already visible
    affordances.  It cannot summon a route or manufacture a missing
    primitive from a keyword.
    """
    if not route_admissible(
        str(profile["route"]),
        work_requirement,
        terms,
        speculative_change=speculative_change,
        observation=observation,
    ):
        return RouteScore(str(profile["route"]), -1, int(profile.get("priority", 0)))
    return RouteScore(
        str(profile["route"]),
        _affordance_evidence(profile, affordances, terms),
        int(profile.get("priority", 0)),
    )


def select_route_profile(
    affordances: Iterable[Any],
    *,
    work_requirement: str,
    terms: frozenset[str],
    speculative_change: str,
    observation: str,
) -> Mapping[str, Any]:
    """Choose the best-scoring admissible route profile."""
    affordances = tuple(affordances)
    return max(
        ROUTE_PROFILES,
        key=lambda profile: score_route(
            profile,
            affordances,
            work_requirement=work_requirement,
            terms=terms,
            speculative_change=speculative_change,
            observation=observation,
        ).sort_key(),
    )
