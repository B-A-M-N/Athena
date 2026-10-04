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


# --- Audit A-04/A-05: structured disclosure drives fallback ----------------

def test_disclosure_inputs_read_mapping_not_getattr():
    from athena.context.disclosure import _disclosure_inputs_from_task

    task = _task(
        "cfg",
        work_intent=WorkIntent.MUTATION,
    )
    task = TaskSpec(
        id="t-inputs",
        objective="cfg",
        work_intent=WorkIntent.MUTATION,
        metadata={
            "_capability_needs": ({"required_capability": "fs"},),
            "_discovery_gaps": (),
        },
    )
    inputs = _disclosure_inputs_from_task(task)
    assert inputs.exact_capability_ids == ("fs",)
    assert inputs.work_intent is WorkIntent.MUTATION


def test_structured_capability_beats_lexical_miss():
    from athena.context.disclosure import fallback_bundle

    class _D:
        def __init__(self, id):
            self.id = id

    descriptors = [_D("fs"), _D("execute"), _D("capabilities")]
    task = TaskSpec(
        id="t-lex",
        objective="actualiza la configuración",
        work_intent=WorkIntent.MUTATION,
        metadata={"_capability_needs": ({"required_capability": "fs"},)},
    )
    bundle = fallback_bundle(descriptors, task)
    assert "fs" in {d.id for d in bundle}
    assert "capabilities" in {d.id for d in bundle}


def test_non_english_intent_gets_foundational_surface():
    from athena.context.disclosure import fallback_bundle

    class _D:
        def __init__(self, id):
            self.id = id

    descriptors = [_D("fs"), _D("execute"), _D("capabilities")]
    for objective in ("edit the config", "actualiza la configuración", "cfg"):
        task = TaskSpec(
            id="t-int",
            objective=objective,
            work_intent=WorkIntent.MUTATION,
            metadata={},
        )
        bundle = fallback_bundle(descriptors, task)
        assert {"fs", "execute"} <= {d.id for d in bundle}, objective


def test_response_turn_lexical_not_used():
    from athena.context.disclosure import fallback_bundle

    class _D:
        def __init__(self, id):
            self.id = id

    descriptors = [_D("fs"), _D("capabilities")]
    task = TaskSpec(
        id="t-resp",
        objective="fix the failing test",
        work_intent=WorkIntent.RESPONSE,
        metadata={},
    )
    bundle = fallback_bundle(descriptors, task)
    assert "fs" not in {d.id for d in bundle}
    assert "capabilities" in {d.id for d in bundle}
