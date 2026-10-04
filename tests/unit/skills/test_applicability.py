"""Applicability gates refuse a skill that does not fit the context.

Extracted from `SkillSelector._applicable` into `athena.skills.applicability`.
Each gate is a hard refusal, so these tests pin the gates individually rather
than only through the selector's end-to-end ranking.
"""

from __future__ import annotations


from athena.skills.applicability import applies_to_context, scope_owner_matches


def _tokens(value: str) -> set[str]:
    return {token for token in str(value).lower().split() if token}


def _check(**overrides):
    """Evaluate the gate with permissive defaults; override per test."""
    base = {
        "applicability": {},
        "meta": {},
        "context": {},
        "incompatible_intents": set(),
        "objective_intents": set(),
        "objective_terms": set(),
        "tokenize": _tokens,
    }
    base.update(overrides)
    return applies_to_context(**base)


def test_empty_applicability_applies():
    assert _check() is True


class TestScopeOwner:
    def test_project_skill_requires_a_project_context(self):
        assert scope_owner_matches(skill_scope="project", meta={}, context={}) is False

    def test_project_skill_requires_a_matching_owner(self):
        assert (
            scope_owner_matches(
                skill_scope="project",
                meta={"project_id": "repo-a"},
                context={"project_id": "repo-b"},
            )
            is False
        )

    def test_matching_project_owner_applies(self):
        assert (
            scope_owner_matches(
                skill_scope="project",
                meta={"project_id": "repo-a"},
                context={"project_id": "repo-a"},
            )
            is True
        )

    def test_principal_owner_requires_a_matching_principal(self):
        assert (
            scope_owner_matches(
                skill_scope="global",
                meta={"user_id": "alice"},
                context={"principal_id": "bob"},
            )
            is False
        )

    def test_owner_without_any_context_is_refused(self):
        """An owner-declared skill must not be assumed to be in scope."""
        assert (
            scope_owner_matches(skill_scope="global", meta={"principal_id": "alice"}, context={})
            is False
        )


def test_required_capability_must_be_available():
    assert _check(applicability={"required_capabilities": ["shell"]}) is False
    assert (
        _check(
            applicability={"required_capabilities": ["shell"]},
            context={"available_capabilities": ["shell", "fs"]},
        )
        is True
    )


def test_required_resource_classes_must_be_available():
    assert _check(applicability={"required_resource_classes": ["network"]}) is False
    assert (
        _check(
            applicability={"required_resource_classes": ["network"]},
            context={"resource_classes": ["network"]},
        )
        is True
    )


def test_required_tags_compare_against_contextual_tags_not_skill_metadata():
    """`required_tags` describes the environment, so contextual tags decide."""
    assert _check(applicability={"required_tags": ["Go"]}) is False
    assert (
        _check(
            applicability={"required_tags": ["go"]},
            context={"tags": ["go", "testing"]},
        )
        is True
    )


def test_task_properties_must_all_match():
    gate = {"task_properties": {"language": "python"}}
    assert _check(applicability=gate) is False
    assert _check(applicability=gate, context={"task_properties": {"language": "go"}}) is False
    assert _check(applicability=gate, context={"task_properties": {"language": "python"}}) is True


def test_required_dependencies_must_be_present():
    assert _check(applicability={"required_dependencies": ["cosign"]}) is False
    assert (
        _check(
            applicability={"required_dependencies": ["cosign"]},
            context={"dependencies": ["cosign"]},
        )
        is True
    )


def test_environment_must_be_declared():
    gate = {"environment": ["linux", "macos"]}
    assert _check(applicability=gate, context={"environment": "windows"}) is False
    assert _check(applicability=gate, context={"environment": "linux"}) is True
    assert _check(applicability={"environment": "linux"}, context={"environment": "linux"}) is True


def test_incompatible_intents_refuse():
    assert (
        _check(
            incompatible_intents={"debugging"},
            objective_intents={"debugging"},
        )
        is False
    )


def test_supported_intents_are_not_a_hard_gate_by_default():
    """Item 11: intent labels rank; they do not gate unless opted in."""
    assert (
        _check(
            applicability={"supported_intents": ["refactor"]},
            objective_intents={"debugging"},
        )
        is True
    )


def test_require_supported_intent_opts_into_the_gate():
    assert (
        _check(
            applicability={
                "supported_intents": ["refactor"],
                "require_supported_intent": True,
            },
            objective_intents={"debugging"},
        )
        is False
    )


def test_known_failure_conditions_refuse_a_matching_objective():
    """A skill documenting this exact failure is not the skill to reach for."""
    assert (
        _check(
            meta={"known_failure_conditions": ["ImportError"]},
            objective_terms={"importerror"},
        )
        is False
    )
    assert (
        _check(
            meta={"known_failure_conditions": ["ImportError"]},
            objective_terms={"refactor"},
        )
        is True
    )
