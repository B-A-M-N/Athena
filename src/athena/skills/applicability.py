"""Applicability gates for one skill against one task context.

Split out of :mod:`athena.skills.selector` at a real ownership boundary:
the selector ranks candidates, while this module decides whether a declared
skill may apply at all.

Every gate is a hard refusal — an unmet gate returns ``False`` and the skill
is not offered.  Gates are ordered cheapest-and-most-declarative first so a
mismatch is rejected before any lexical work happens.

Intent labels are deliberately *not* a hard gate unless the skill explicitly
opts in: a skill whose instructions are useful should still apply to a task
whose objective wording does not match a fixed label (audit item 11).
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["applies_to_context", "scope_owner_matches"]


def _declared_intents(value: Any) -> set[str]:
    return {str(item) for item in (value or ())}


def _as_set(value: frozenset[str] | set[str] | None) -> set[str]:
    return set(value or ())


def scope_owner_matches(
    *,
    skill_scope: str,
    meta: Mapping[str, Any],
    context: Mapping[str, Any],
) -> bool:
    """Whether the skill's declared owner matches the requesting scope.

    A skill scoped to a project or a principal may only be offered inside
    that owner.  An owner-declared skill with no corresponding context is
    refused rather than assumed to be in scope.
    """
    if skill_scope == "project":
        project_id = context.get("project_id")
        if not project_id:
            return False
        owner = meta.get("project_id") or meta.get("owner")
        if owner and str(owner) != str(project_id):
            return False
    owner = meta.get("user_id") or meta.get("principal_id")
    if owner:
        principal = context.get("principal_id")
        if not principal or str(owner) != str(principal):
            return False
    return True


def _resources_satisfied(required: Any, available: Any) -> bool:
    if not required:
        return True
    return {str(value) for value in required}.issubset({str(value) for value in available or ()})


def applies_to_context(
    *,
    applicability: Mapping[str, Any],
    meta: Mapping[str, Any],
    context: Mapping[str, Any],
    incompatible_intents: frozenset[str] | set[str],
    objective_intents: frozenset[str] | set[str],
    objective_terms: frozenset[str] | set[str],
    tokenize,
) -> bool:
    """Whether every declared applicability gate holds for this context.

    ``tokenize`` is the selector's bounded tokenizer, injected rather than
    imported so this module stays free of a dependency on the selector.
    """
    if not scope_owner_matches(
        skill_scope=str((context.get("_skill_scope") or "global")),
        meta=meta,
        context=context,
    ):
        return False

    # Hard incompatible intents refuse outright.
    incompatible = _as_set(incompatible_intents)
    objective = _as_set(objective_intents)
    if incompatible & objective:
        return False
    if objective and _declared_intents(context.get("incompatible_intents")) & objective:
        return False

    supported = _declared_intents(applicability.get("supported_intents"))
    if applicability.get("require_supported_intent") and objective and supported:
        if not (objective & supported):
            return False

    required_caps = applicability.get("required_capabilities") or meta.get("required_capabilities")
    if required_caps and not {str(v) for v in required_caps}.issubset(
        {str(v) for v in (context.get("available_capabilities") or ())}
    ):
        return False
    if not _resources_satisfied(
        applicability.get("required_resource_classes"),
        context.get("resource_classes"),
    ):
        return False

    # ``required_tags`` describes environmental/task requirements, so compare
    # against the task's contextual tags rather than the skill's own
    # descriptive metadata (audit item 13).
    required_tags = applicability.get("required_tags")
    if required_tags:
        contextual = {str(v).casefold() for v in (context.get("tags") or ())}
        wanted = {str(v).casefold() for v in required_tags}
        if not wanted.issubset(contextual):
            return False

    task_properties = applicability.get("task_properties")
    if task_properties:
        actual = context.get("task_properties")
        if not isinstance(actual, Mapping):
            return False
        if any(str(actual.get(key)) != str(value) for key, value in task_properties.items()):
            return False

    required_deps = applicability.get("required_dependencies") or meta.get("required_dependencies")
    if required_deps and not {str(v) for v in required_deps}.issubset(
        {str(v) for v in (context.get("dependencies") or ())}
    ):
        return False

    environment = applicability.get("environment")
    if environment:
        allowed = (
            {str(v) for v in environment}
            if isinstance(environment, (list, tuple, set))
            else {str(environment)}
        )
        if str(context.get("environment")) not in allowed:
            return False

    # A skill that documents the failure this objective already describes is
    # not the skill to reach for.
    failure_terms = set(
        tokenize(" ".join(str(v) for v in (meta.get("known_failure_conditions") or ())))
    )
    if failure_terms & _as_set(objective_terms):
        return False
    return True
