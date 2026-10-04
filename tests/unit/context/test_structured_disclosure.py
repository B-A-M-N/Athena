"""Audit items 13/14: structured task semantics over English wording."""

from __future__ import annotations


from athena.context.disclosure import is_action_turn, is_definite_response_turn
from athena.protocol.evidence import WorkIntent
from athena.protocol.tasks import TaskSpec


def _task(objective: str, *, work_intent: WorkIntent | None = None):
    return TaskSpec(
        id="t-structured",
        objective=objective,
        work_intent=work_intent,
        metadata={},
    )


def test_structured_intent_overrides_lexical_classification():
    """WorkIntent.MUTATION is authoritative even for prose-shaped wording."""
    task = _task("please write me a poem about spring flowers", work_intent=WorkIntent.MUTATION)
    assert is_action_turn(task) is True
    assert is_definite_response_turn(task) is False


def test_structured_response_intent_overrides_action_wording():
    """WorkIntent.RESPONSE is authoritative even for imperative wording."""
    task = _task("fix the failing test in module X", work_intent=WorkIntent.RESPONSE)
    assert is_definite_response_turn(task) is True


def test_lexical_fallback_classifies_action_objective():
    """Without structured intent, action wording still classifies as work."""
    task = _task("fix the failing test in module X")
    assert is_action_turn(task) is True


def test_lexical_fallback_classifies_response_objective():
    """Without structured intent, response wording still classifies as response."""
    task = _task("explain recursion in plain language")
    assert is_definite_response_turn(task) is True


def test_paraphrased_action_objectives_get_equivalent_classification():
    """Paraphrased action wording is materially equivalent without structured intent."""
    for objective in (
        "fix the failing test in module X",
        "please repair the broken test in module X",
        "module X has a failing test; please fix it",
    ):
        assert is_action_turn(_task(objective)) is True, objective


def test_non_english_objective_is_not_definite_response():
    """A non-English objective is not classified as response-only by default."""
    task = _task("このファイルを修正してください")
    assert is_action_turn(task) is True
