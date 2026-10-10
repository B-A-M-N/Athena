"""Turn-intent channel and kind classification.

Extracted from `strategy.py` into `athena.turn_intent`.  The invariant that
matters most is the channel/kind split: only a *definitely* self-contained
turn suppresses tools, and every ambiguous turn — workspace questions,
continuations, referential phrases — stays tool-eligible even when its
advisory kind is RESPONSE.
"""

from __future__ import annotations

import pytest

from athena.strategy_constants import (
    DEFINITELY_RESPONSE_ONLY,
    EXECUTION,
    MAY_REQUIRE_OBSERVATION_OR_ACTION,
    MUTATION,
    OBSERVATION,
    RESPONSE,
)
from athena.turn_intent import is_explicit_response_turn, resolve_turn_intent


class TestChannelEligibility:
    """Tool suppression is reserved for definite self-contained turns."""

    @pytest.mark.parametrize(
        "objective",
        ["hi", "thanks!", "what is 2+2?", "write a poem about rain", "make a joke"],
    )
    def test_self_conversation_suppresses_tools(self, objective):
        intent = resolve_turn_intent(objective)
        assert intent.channel == DEFINITELY_RESPONSE_ONLY
        assert is_explicit_response_turn(objective) is True

    @pytest.mark.parametrize(
        "objective",
        [
            "what changed in this repo?",
            "why did the test crash yesterday?",
            "look at the logs and tell me why it crashed",
            "go ahead",
            "then commit it",
            "fix the failing import",
        ],
    )
    def test_ambiguous_turns_stay_tool_eligible(self, objective):
        """A workspace question or continuation must never be answerable
        'from nothing', even when its advisory kind is RESPONSE."""
        intent = resolve_turn_intent(objective)
        assert intent.channel == MAY_REQUIRE_OBSERVATION_OR_ACTION
        assert is_explicit_response_turn(objective) is False


class TestKindAndEvidence:
    def test_response_about_observable_state_still_requires_evidence(self):
        """Kind stays RESPONSE, but answering must not be a bare assertion."""
        intent = resolve_turn_intent("what changed in this repo?")
        assert intent.kind == RESPONSE
        assert intent.requires_observable_work is True

    def test_observability_reference_requires_evidence(self):
        """A turn naming observable state is evidence-bearing. The F05 corpus
        ratchet requires OBSERVATION when admission proved an explicit
        observation frame with no mutation authorization."""
        intent = resolve_turn_intent("look at the logs and tell me why it crashed")
        assert intent.kind == OBSERVATION
        assert intent.requires_observable_work is True

    def test_explicit_execution_frame(self):
        intent = resolve_turn_intent("run the tests")
        assert intent.kind == EXECUTION
        assert intent.requires_observable_work is True

    def test_explicit_mutation_frame(self):
        intent = resolve_turn_intent("fix the failing import in src/athena/store.py")
        assert intent.kind == MUTATION
        assert intent.requires_observable_work is True

    def test_identifier_like_prompt_is_not_a_command(self):
        """A fixture/label identifier is not an action frame by itself."""
        intent = resolve_turn_intent("TASK_ID_12345")
        assert intent.kind == RESPONSE
        assert intent.requires_observable_work is False

    def test_hypothetical_is_knowledge_not_observation(self):
        """'what happens if' asks about general behavior, not current state."""
        intent = resolve_turn_intent("what happens if I run pytest?")
        assert intent.requires_observable_work is False


class TestDeterminism:
    @pytest.mark.parametrize(
        "objective",
        ["run the tests", "what changed in this repo?", "", "continue"],
    )
    def test_same_objective_yields_the_same_intent(self, objective):
        first = resolve_turn_intent(objective)
        second = resolve_turn_intent(objective)
        assert first == second
