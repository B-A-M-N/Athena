"""The bar for proposing a reusable procedure from a transcript.

Extracted from `skills/candidates.py` into
`athena.skills.procedure_evidence`.  The invariant pinned here is the one
that keeps drafts from being proposed on thin evidence: **two successful
calls establish a trace, not a reusable skill.**  An explicit process signal
*and* an observable verification signal are both required.
"""

from __future__ import annotations

from types import SimpleNamespace

from athena.skills.procedure_evidence import (
    evidence_refs,
    render_procedure_body,
    output_shape,
    procedure_evidence,
    repeatable_procedure_evidence,
    transcript_text,
)


def _message(text: str = "", *, message_id: str | None = None):
    return SimpleNamespace(
        text=text,
        content=None,
        conversation_text=lambda: text,
        blocks=(),
        id=message_id,
    )


class TestRepeatableProcedureEvidence:
    def test_no_evidence_never_qualifies(self):
        assert repeatable_procedure_evidence([_message("steps: run tests")], []) is False

    def test_process_without_verification_does_not_qualify(self):
        """A recipe with no observable validation is not a proven skill."""
        assert (
            repeatable_procedure_evidence(
                [_message("Steps: run the test suite then deploy")], ["call-1"]
            )
            is False
        )

    def test_verification_without_process_does_not_qualify(self):
        """Tests passed, but no repeatable procedure was described."""
        assert (
            repeatable_procedure_evidence([_message("all tests passed, exit_code 0")], ["call-1"])
            is False
        )

    def test_process_and_verification_qualify(self):
        assert (
            repeatable_procedure_evidence(
                [_message("Steps: run pytest; verified with exit_code 0")], ["call-1"]
            )
            is True
        )

    def test_objective_text_counts_as_a_signal(self):
        """The objective is part of what the run was trying to do."""
        assert (
            repeatable_procedure_evidence(
                [_message("exit_code 0")], ["call-1"], objective="make this procedure repeatable"
            )
            is True
        )


class TestTranscriptText:
    def test_uses_conversation_projection_when_present(self):
        assert "hello" in transcript_text([_message("hello")])

    def test_accepts_plain_strings(self):
        assert transcript_text(["plain text"]) == "plain text"

    def test_skips_none_entries(self):
        assert transcript_text([None]) == ""

    def test_survives_a_failing_accessor(self):
        class _Broken:
            def conversation_text(self):
                raise RuntimeError("boom")

            text = "fallback"
            content = None
            output = None
            blocks = ()

        assert "fallback" in transcript_text([_Broken()])


class TestOutputShape:
    def test_empty_is_blank(self):
        assert output_shape("") == ""

    def test_non_json_is_described(self):
        assert output_shape("not json") == "a non-JSON result"

    def test_object_keys_are_sorted_and_bounded(self):
        assert output_shape('{"b": 1, "a": 2}') == "object keys a, b"

    def test_array_and_scalar_shapes(self):
        assert output_shape("[1,2]") == "array"
        assert output_shape("3") == "int"


class TestProcedureEvidence:
    def _call(self, capability_id="fs.read", call_id="call-1", **arguments):
        return SimpleNamespace(capability_id=capability_id, call_id=call_id, arguments=arguments)

    def test_lists_capabilities_steps_and_observations(self):
        evidence = procedure_evidence([_message("Steps: read then check")], [self._call()])
        assert evidence["capabilities"] == ["fs.read"]
        assert evidence["steps"] and "fs.read" in evidence["steps"][0]
        assert evidence["observations"]

    def test_deduplicates_capabilities(self):
        evidence = procedure_evidence(
            [],
            [self._call(call_id="c1"), self._call(call_id="c2")],
        )
        assert evidence["capabilities"] == ["fs.read"]

    def test_steps_require_substituting_task_local_values(self):
        """A draft must not encode one run's concrete arguments as the procedure."""
        evidence = procedure_evidence([], [self._call(path="/tmp/x")])
        assert "substitute task-local values" in evidence["steps"][0]

    def test_verification_instruction_reflects_the_transcript(self):
        verified = procedure_evidence([_message("steps; tests passed")], [self._call()])[
            "verification"
        ]
        unverified = procedure_evidence([], [self._call()])["verification"]
        assert verified != unverified
        assert "acceptance criteria" in verified

    def test_stopping_rule_is_present(self):
        assert "Stop after" in procedure_evidence([], [self._call()])["stopping"]


class TestEvidenceRefs:
    def test_collects_message_ids_deduplicated_and_bounded(self):
        refs = evidence_refs([_message("a", message_id="m1"), _message("b", message_id="m1")])
        assert refs == ["m1"]

    def test_bound_is_enforced(self):
        many = [_message("x", message_id=f"m{i}") for i in range(50)]
        assert len(evidence_refs(many)) <= 16


class TestRenderProcedureBody:
    def _call(self, capability_id="fs.read", **arguments):
        return SimpleNamespace(
            capability_id=capability_id, call_id="c-" + capability_id, arguments=arguments
        )

    def test_without_calls_the_body_is_the_advisory_shell(self):
        body = render_procedure_body("do the thing", [_message("hello")], calls=[])
        assert body.startswith("# do-the-thing")
        assert "Guidance only" in body
        assert "## Procedure" in body
        # No observed procedure is asserted without evidence.
        assert "## Operational procedure" not in body

    def test_with_calls_the_evidence_is_rendered(self):
        body = render_procedure_body(
            "fix the failing test", [_message("Steps: run pytest")], calls=[self._call()]
        )
        assert "## Operational procedure" in body
        assert "fs.read" in body

    def test_empty_objective_falls_back_to_a_named_slug(self):
        body = render_procedure_body("", [_message("x")], calls=[])
        assert body.startswith("# reusable-procedure")

    def test_escapes_unsafe_characters_in_the_heading(self):
        body = render_procedure_body("fix src/a.py! now", [_message("x")], calls=[])
        assert body.startswith("# fix-src-a-py-now")
