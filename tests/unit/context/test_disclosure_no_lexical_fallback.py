"""Disclosure must never fall back to lexical inference once typed intent exists.

Once a structured WorkIntent is present on a task, every runtime component
that reads intent must use that typed value. The lexical objective grammar
is a legacy signal for unclassified tasks only; a typed intent of MUTATION
must not be silently downgraded to RESPONSE by an objective that reads as
a question.
"""

from __future__ import annotations

from athena.context.disclosure import (
    fallback_bundle,
    is_action_turn,
    is_definite_response_turn,
)
from athena.protocol.capabilities import CapabilityDescriptor
from athena.protocol.evidence import WorkIntent
from athena.protocol.tasks import TaskSpec


def _descriptor(identifier: str) -> CapabilityDescriptor:
    return CapabilityDescriptor(
        id=identifier, description=identifier, input_schema={"type": "object"}
    )


def _task(objective: str, work_intent: WorkIntent) -> TaskSpec:
    return TaskSpec(id="t-typed", objective=objective, work_intent=work_intent)


def test_typed_mutation_intent_never_becomes_response_from_question_wording():
    """An objective that lexical-classifies as RESPONSE must not override a
    typed MUTATION intent in any disclosure predicate or fallback bundle."""
    objective = "What does the current implementation look like?"
    task = _task(objective, WorkIntent.MUTATION)

    assert is_action_turn(task) is True
    assert is_definite_response_turn(task) is False


def test_typed_response_intent_never_becomes_action_from_imperative_wording():
    """An objective that lexical-classifies as MUTATION must not override a
    typed RESPONSE intent."""
    objective = "Fix the failing test in module X"
    task = _task(objective, WorkIntent.RESPONSE)

    assert is_definite_response_turn(task) is True
    assert is_action_turn(task) is False


def test_typed_mutation_intent_fallback_bundle_excludes_lexical_bundles():
    """With typed MUTATION intent, the fallback bundle uses the intent map,
    not lexical objective analysis -- even when the objective names no
    file or action word."""
    descriptors = [
        _descriptor("fs"),
        _descriptor("execute"),
        _descriptor("memory"),
        _descriptor("session_search"),
        _descriptor("capabilities"),
    ]
    task = _task("hello world", WorkIntent.MUTATION)
    bundle_ids = {d.id for d in fallback_bundle(descriptors, task)}

    # MUTATION intent selects {fs, execute}, never the lexical bundle.
    assert "fs" in bundle_ids
    assert "execute" in bundle_ids
    assert "memory" not in bundle_ids
    assert "session_search" not in bundle_ids


def test_typed_external_action_intent_selects_execution_bundle():
    """EXTERNAL_ACTION intent selects {execute}, not the response or lexical
    bundle, even when the objective is otherwise neutral prose."""
    descriptors = [
        _descriptor("fs"),
        _descriptor("execute"),
        _descriptor("memory"),
        _descriptor("capabilities"),
    ]
    task = _task("say something", WorkIntent.EXTERNAL_ACTION)
    bundle_ids = {d.id for d in fallback_bundle(descriptors, task)}

    assert "execute" in bundle_ids
    assert "fs" not in bundle_ids


def test_typed_observation_intent_selects_memory_bundle():
    """OBSERVATION intent selects {memory, session_search}, not fs/execute."""
    descriptors = [
        _descriptor("fs"),
        _descriptor("execute"),
        _descriptor("memory"),
        _descriptor("session_search"),
        _descriptor("capabilities"),
    ]
    task = _task("fix the build", WorkIntent.OBSERVATION)
    bundle_ids = {d.id for d in fallback_bundle(descriptors, task)}

    assert "memory" in bundle_ids
    assert "session_search" in bundle_ids
    assert "fs" not in bundle_ids
    assert "execute" not in bundle_ids


def test_typed_artifact_intent_selects_fs_bundle():
    """ARTIFACT intent selects {fs}, not execute or lexical bundles."""
    descriptors = [
        _descriptor("fs"),
        _descriptor("execute"),
        _descriptor("capabilities"),
    ]
    task = _task("explain the architecture", WorkIntent.ARTIFACT)
    bundle_ids = {d.id for d in fallback_bundle(descriptors, task)}

    assert "fs" in bundle_ids
    assert "execute" not in bundle_ids


def test_lexical_fallback_only_without_typed_intent():
    """Without structured intent, the lexical fallback remains as a bridge.
    The task "fix the failing test" should get the repair bundle."""
    from athena.context.disclosure import _fallback_bundle_ids

    task = TaskSpec(id="t-lex", objective="fix the failing test")
    ids = set(_fallback_bundle_ids(task.objective))
    assert "diagnostics" in ids or "fs" in ids or "execute" in ids
