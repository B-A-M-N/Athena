"""Referential continuation turns must map to a typed completion intent.

The lexical turn-intent classifier returns richer labels than the protocol
`WorkIntent` enum has members for.  Notably a *continuation* ("continue",
"go ahead", "then commit it") has no member, and converting it unguarded
raised `ValueError` and crashed task intake for every such turn.

A continuation cannot be typed as a response: it carries no answer of its
own, so accepting prose would satisfy it.  It maps to `OBSERVATION` so
termination still requires real work evidence.
"""

from __future__ import annotations

import pathlib

import pytest

from athena.protocol.evidence import WorkIntent
from athena.service.task_intake import _work_intent_for
from athena.turn_intent import resolve_turn_intent


class TestContinuationTurnsDoNotRaise:
    @pytest.mark.parametrize(
        "objective",
        ["continue", "go ahead", "then commit it", "keep going", "proceed"],
    )
    def test_a_continuation_turn_is_admitted(self, objective):
        assert resolve_turn_intent(objective).kind == "continuation"
        # Without prior action-shaped work, continuation fails closed to
        # OBSERVATION; with a prior action intent it inherits that intent.
        assert _work_intent_for(objective) is WorkIntent.OBSERVATION
        assert (
            _work_intent_for(objective, prior_intent=WorkIntent.MUTATION)
            is WorkIntent.MUTATION
        )

    def test_a_continuation_is_not_satisfiable_by_a_response(self):
        """Typing it as RESPONSE would let prose satisfy a referential turn."""
        assert _work_intent_for("continue") is not WorkIntent.RESPONSE


class TestTypedIntentsPassThroughUnchanged:
    @pytest.mark.parametrize(
        ("objective", "expected"),
        [
            ("fix the failing import in src/athena/store.py", WorkIntent.MUTATION),
            ("run the tests", WorkIntent.EXECUTION),
            ("hi", WorkIntent.RESPONSE),
            ("what changed in this repo?", WorkIntent.RESPONSE),
        ],
    )
    def test_labels_with_a_member_are_preserved(self, objective, expected):
        assert _work_intent_for(objective) is expected

    def test_every_admitted_label_is_a_valid_member(self):
        for objective in ("continue", "fix the bug", "hi", "deploy it", "summarize"):
            assert isinstance(_work_intent_for(objective), WorkIntent)


class TestCallSitesUseTheMapping:
    """The helper is only a fix if the intake paths actually call it.

    A direct unit test of the helper cannot catch a call site reverting to
    the unguarded conversion, so the call sites themselves are pinned.
    """

    @pytest.mark.parametrize(
        "path",
        ["src/athena/service/task_intake.py"],
    )
    def test_intake_never_converts_a_turn_kind_directly(self, path):
        source = pathlib.Path(path).read_text(encoding="utf-8")
        assert "WorkIntent(resolve_turn_intent(" not in source, (
            "task_intake must map turn kinds through _work_intent_for"
        )
        # The definition plus the intake call site must both use the
        # mapping; continuation resolution delegates prior intent through
        # the same helper rather than converting raw turn kinds directly.
        assert source.count("_work_intent_for(") >= 2, (
            "intake must define and call the work-intent mapping"
        )
