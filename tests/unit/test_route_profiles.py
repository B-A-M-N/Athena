"""Route catalog admissibility and evidence scoring.

Extracted from `strategy.select_strategy` into `athena.route_profiles`.  The
load-bearing properties are:

* a keyword alone must never admit an advanced route;
* identity is only a weak prior, so declared tags/effects/proof must be able
  to outrank a longer list of familiar substrings;
* an empty inventory scores every admissible route equally, so the tie
  breaks toward the simplest sufficient route rather than by chance.
"""

from __future__ import annotations

from athena.route_profiles import (
    ROUTE_PROFILES,
    matches_identifier,
    route_admissible,
    route_kind_for,
    score_route,
    select_route_profile,
    tokens,
)
from athena.strategy import StrategyAffordance

SPECULATIVE = "speculative_change"
OBSERVATION = "observation"
NO_TERMS: frozenset[str] = frozenset()


def _affordance(
    identifier: str,
    *,
    available: bool = True,
    tags: tuple[str, ...] = (),
    effects: tuple[str, ...] = (),
    proof: dict | None = None,
    description: str = "",
) -> StrategyAffordance:
    return StrategyAffordance(
        id=identifier,
        available=available,
        dependency_ready=True,
        environment_compatible=True,
        tags=tuple(tags),
        effects=tuple(effects),
        proof=dict(proof or {}),
        description=description,
    )


def _profile(route: str):
    return next(p for p in ROUTE_PROFILES if p["route"] == route)


class TestRouteAdmissible:
    def test_fusion_requires_speculative_work(self):
        assert route_admissible(
            "fusion", SPECULATIVE, NO_TERMS, speculative_change=SPECULATIVE, observation=OBSERVATION
        )
        assert not route_admissible(
            "fusion", OBSERVATION, NO_TERMS, speculative_change=SPECULATIVE, observation=OBSERVATION
        )

    def test_evidence_acquisition_admitted_by_observation_or_terms(self):
        assert route_admissible(
            "evidence_acquisition",
            OBSERVATION,
            NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        assert route_admissible(
            "evidence_acquisition",
            "observable_work_required",
            frozenset({"research"}),
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        assert not route_admissible(
            "evidence_acquisition",
            "observable_work_required",
            NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )

    def test_keyword_alone_cannot_admit_an_advanced_route(self):
        """A big inventory plus an unrelated objective must not pick fusion."""
        assert not route_admissible(
            "fusion",
            OBSERVATION,
            frozenset({"evidence"}),
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )

    def test_direct_is_always_admissible(self):
        assert route_admissible(
            "direct",
            "response_only",
            NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )


class TestScoreRoute:
    def test_inadmissible_route_scores_negative(self):
        score = score_route(
            _profile("fusion"),
            (),
            work_requirement=OBSERVATION,
            terms=NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        assert score.evidence == -1
        assert score.admissible is False

    def test_declared_tags_outrank_identity(self):
        """Tags must outscore a bare identifier match (P1-24).

        Identity is only a weak prior: a route may not win by having more
        familiar substrings than a competitor that actually declares the
        route's tags.
        """
        profile = _profile("evidence_acquisition")
        # Identity-only: a preferred id, no declared tags, no effects.
        identity_only = score_route(
            profile,
            (_affordance("research.search"),),
            work_requirement=OBSERVATION,
            terms=NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        # Declared tags on a *different* provider id.
        declared_tags = score_route(
            profile,
            (_affordance("vendor.other", tags=("research", "evidence")),),
            work_requirement=OBSERVATION,
            terms=NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        assert identity_only.evidence >= 1, "identity should still score something"
        assert declared_tags.evidence > identity_only.evidence, (
            "declared tags must outrank a bare identifier match"
        )

    def test_validation_proof_adds_evidence(self):
        without = score_route(
            _profile("direct"),
            (_affordance("capabilities.list", effects=("execute",)),),
            work_requirement="observable_work_required",
            terms=NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        with_proof = score_route(
            _profile("direct"),
            (_affordance("capabilities.list", effects=("execute",), proof={"all_passed": True}),),
            work_requirement="observable_work_required",
            terms=NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        assert with_proof.evidence == without.evidence + 1


class TestSelectRouteProfile:
    def test_empty_inventory_breaks_toward_the_simplest_route(self):
        chosen = select_route_profile(
            (),
            work_requirement="observable_work_required",
            terms=NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        # `direct` carries priority 1 and is the only admissible fallback.
        assert chosen["route"] == "direct"

    def test_speculative_work_selects_fusion_when_visible(self):
        chosen = select_route_profile(
            (_affordance("fusion.run", tags=("fusion", "experiment")),),
            work_requirement=SPECULATIVE,
            terms=NO_TERMS,
            speculative_change=SPECULATIVE,
            observation=OBSERVATION,
        )
        assert chosen["route"] == "fusion"


class TestHelpers:
    def test_identifier_match_is_exact_or_namespaced(self):
        assert matches_identifier("fs", "fs")
        assert matches_identifier("fs.read", "fs")
        assert not matches_identifier("fss.read", "fs")

    def test_route_kind_is_operator_visible(self):
        assert route_kind_for("direct") == "existing_primitive"
        assert route_kind_for("fusion") == "fusion_shadow"
        assert route_kind_for("unknown") == "affordance_gap"

    def test_tokens_are_bounded_alphanumeric(self):
        # Underscores and punctuation are separators, not token content.
        assert tokens("Hello, World_2!") == ("hello", "world", "2")
