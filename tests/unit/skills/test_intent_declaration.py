"""Reading a skill's declared intents and applicability.

Split from `SkillSelector` into `athena.skills.intent_declaration`.  The
contract pinned here: **a declaration wins over inference.**  Classification
is only a fallback for skills that declare nothing, so an explicit
declaration is never second-guessed by keyword inference over the skill's
own prose.
"""

from __future__ import annotations

from athena.skills.intent_declaration import (
    applicability,
    athena_metadata,
    declared_intents,
    effective_intents,
    incompatible_intents,
    intent_matches,
)


class _Skill:
    def __init__(self, athena=None, name="n", description="d", triggers=()):
        self.metadata = {"athena": athena} if athena is not None else {}
        self.name = name
        self.description = description
        self.triggers = tuple(triggers)


class TestMetadataReads:
    def test_missing_metadata_reads_empty(self):
        assert athena_metadata(_Skill()) == {}

    def test_non_mapping_metadata_reads_empty(self):
        assert athena_metadata(_Skill(athena="nope")) == {}

    def test_declared_metadata_is_returned(self):
        assert athena_metadata(_Skill({"evidence": {}})) == {"evidence": {}}

    def test_missing_applicability_reads_empty(self):
        assert applicability(_Skill({"evidence": {}})) == {}

    def test_non_mapping_applicability_reads_empty(self):
        assert applicability(_Skill({"applicability": "nope"})) == {}


class TestDeclaredIntents:
    def test_case_is_folded(self):
        assert declared_intents(
            _Skill({"supported_intents": ["Debugging"]}), "supported_intents"
        ) == {"debugging"}

    def test_applicability_wins_over_metadata(self):
        skill = _Skill({"applicability": {"supported_intents": ["a"]}, "supported_intents": ["b"]})
        assert declared_intents(skill, "supported_intents") == {"a"}

    def test_incompatible_intents_are_read(self):
        assert incompatible_intents(_Skill({"incompatible_intents": ["Release"]})) == {"release"}

    def test_absent_declaration_is_empty(self):
        assert declared_intents(_Skill(), "supported_intents") == frozenset()


class TestEffectiveIntents:
    def test_a_declaration_wins_over_text_inference(self):
        """The skill says what it supports; its prose must not override it."""
        skill = _Skill({"supported_intents": ["custom"]}, description="deploy the service")
        assert effective_intents(skill) == {"custom"}

    def test_text_inference_is_the_fallback(self):
        skill = _Skill({}, description="fix the failing test", triggers=("pytest",))
        assert "debugging" in effective_intents(skill)

    def test_intent_matches_intersects_with_the_objective(self):
        skill = _Skill({"supported_intents": ["debugging", "release"]})
        assert intent_matches(skill, frozenset({"debugging", "deployment"})) == {"debugging"}
