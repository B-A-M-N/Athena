"""Deterministic skill relevance scoring.

Extracted from `SkillSelector` into `athena.skills.scoring`.  The
load-bearing rule pinned here is that **proposal confidence is not
reliability**: verified reuse adds a small bounded bonus, but exact observed
failures subtract a larger one, so a plausible skill that repeatedly did
harm loses preference instead of staying selected forever.
"""

from __future__ import annotations

import re

import pytest

from athena.skills.scoring import score_skill, selection_evidence, trigger_score

_TOKEN_RE = re.compile(r"[a-zA-Z0-9]+")


def _tokens(text: str) -> list[str]:
    return [w.lower() for w in _TOKEN_RE.findall(text or "")]


def _meta(evidence=None, intents=None):
    ath = {"evidence": evidence or {}}
    if intents:
        ath["supported_intents"] = intents
    return lambda _skill: ath


def _intent_matches(skill, objective_intents):
    declared = set(skill.metadata.get("athena", {}).get("supported_intents") or ())
    return frozenset(declared & set(objective_intents))


class _Skill:
    def __init__(self, description="", triggers=(), evidence=None, intents=None):
        self.description = description
        self.triggers = tuple(triggers)
        self.metadata = {
            "athena": {"evidence": evidence or {}}
            | ({"supported_intents": intents} if intents else {})
        }


def _score(skill, tokens=frozenset(), intents=frozenset()):
    return score_skill(
        skill,
        objective_tokens=tokens,
        objective_intents=intents,
        tokens=_tokens,
        athena_metadata=_meta(
            skill.metadata["athena"].get("evidence"),
            skill.metadata["athena"].get("supported_intents"),
        ),
        intent_matches=_intent_matches,
    )


class TestTriggerScore:
    def test_an_exact_trigger_match_scores_highest(self):
        assert trigger_score("pytest", {"pytest"}, _tokens) == 3.0

    def test_a_partial_match_scores_proportionally(self):
        assert trigger_score("run tests", {"run", "tests"}, _tokens) == pytest.approx(1.5)

    def test_half_overlap_scores_half(self):
        assert trigger_score("run lint", {"run"}, _tokens) == pytest.approx(0.75)

    def test_no_overlap_scores_zero(self):
        assert trigger_score("deploy", {"pytest"}, _tokens) == 0.0

    def test_an_empty_trigger_scores_zero(self):
        assert trigger_score("", {"run"}, _tokens) == 0.0


class TestFailureDominatesSuccess:
    def test_verified_reuse_raises_the_score(self):
        assert _score(_Skill(evidence={"verified_reuses": 3})) > _score(_Skill())

    def test_observed_failures_lower_the_score(self):
        assert _score(_Skill(evidence={"failed_reuses": 3})) < _score(_Skill())

    def test_failures_outweigh_equivalent_success(self):
        """A skill with more failures than successes must score below a
        neutral one -- otherwise it stays selected forever."""
        assert _score(_Skill(evidence={"failed_reuses": 3})) < _score(_Skill())
        assert _score(_Skill(evidence={"verified_reuses": 3})) > _score(_Skill())

    def test_history_contributions_are_capped(self):
        """Volume of history alone must not dominate the score."""
        capped = _score(_Skill(triggers=["pytest"], evidence={"verified_reuses": 999}))
        modest = _score(_Skill(triggers=["pytest"], evidence={"verified_reuses": 3}))
        assert capped == modest


class TestIntentAndOverlap:
    def test_intent_match_raises_the_score(self):
        skill = _Skill(intents=["debugging"])
        assert _score(skill, set(), frozenset({"debugging"})) > _score(skill, set(), frozenset())

    def test_description_overlap_raises_the_score(self):
        assert _score(_Skill("run the tests"), {"run", "tests"}) > _score(
            _Skill(), {"run", "tests"}
        )


class TestSelectionEvidence:
    def _evidence(self, skill, tokens, score):
        return selection_evidence(
            skill,
            objective_tokens=tokens,
            objective_intents=frozenset(),
            score=score,
            tokens=_tokens,
            athena_metadata=_meta(skill.metadata["athena"].get("evidence")),
            intent_matches=_intent_matches,
        )

    def test_matched_triggers_are_labelled(self):
        labels = self._evidence(_Skill(triggers=["pytest"]), {"pytest"}, 1.0)
        assert "trigger_matches:pytest" in labels

    def test_unmatched_triggers_are_absent(self):
        labels = self._evidence(_Skill(triggers=["pytest"]), {"lint"}, 1.0)
        assert not [x for x in labels if x.startswith("trigger_matches:")]

    def test_observed_history_is_labelled(self):
        labels = self._evidence(
            _Skill(evidence={"verified_reuses": 2, "failed_reuses": 1}), set(), 0.0
        )
        assert "verified_reuses:2" in labels and "failed_reuses:1" in labels

    def test_the_score_is_always_labelled(self):
        labels = self._evidence(_Skill(), set(), 1.5)
        assert "score:1.500000" in labels

    def test_every_decision_is_explainable(self):
        assert self._evidence(_Skill(), set(), 0.0)
