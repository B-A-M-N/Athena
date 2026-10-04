"""Projecting a synthetic capability onto its durable generated-capability record.

Split out of :class:`~athena.synthesis.promotion.Promotion` at a real
ownership boundary: promotion owns *deciding and performing* a promotion;
this module owns the shape of the durable record a promoted capability becomes.

Two details make the projection more than a field copy:

* ``task_scope`` is only populated for task- and candidate-scoped records. A
  promoted capability has been widened on purpose, and leaving a stale task
  scope behind would make it still look owned by the task it came from.
* ``quality_score`` falls back to ``0.0`` only when the proof record has no
  score at all. The proof record itself is carried verbatim alongside it, so a
  reader can tell an absent score from a genuine zero.
"""

from __future__ import annotations

from typing import Any

from athena.affordances.models import GeneratedCapability

__all__ = ["generated_record_from_synthetic"]


def generated_record_from_synthetic(
    cap: Any,
    *,
    scope: Any,
    proof_record: dict,
    project_scope: str | None = None,
    user_scope: str | None = None,
    effect_values: Any,
    authority_values: Any,
    dependency_lock: Any,
    task_scopes: tuple,
    validation_state: str = "VALIDATED",
    provenance: dict | None = None,
) -> GeneratedCapability:
    """Project ``cap`` onto its durable :class:`GeneratedCapability` record."""
    return GeneratedCapability(
        id=cap.id,
        name=cap.name,
        description=cap.description,
        implementation=cap.code,
        runtime=cap.runtime,
        input_schema=cap.input_schema,
        output_schema=cap.output_schema,
        declared_effects=frozenset(effect_values),
        effective_authority=frozenset(authority_values),
        required_dependencies=cap.required_dependencies,
        required_capabilities=cap.required_capabilities,
        evidence_dependencies=cap.evidence_dependencies,
        scope=scope,
        task_scope=(cap.task_id if scope in task_scopes else None),
        project_scope=project_scope,
        user_scope=user_scope,
        provenance=cap.provenance if provenance is None else provenance,
        validation_state=validation_state,
        proof_record=proof_record,
        lifecycle_state=cap.lifecycle_state,
        family_id=cap.family_id,
        revision=cap.revision,
        parent_revision=cap.parent_revision,
        active_revision=cap.active_revision,
        supersedes=cap.supersedes,
        superseded_by=cap.superseded_by,
        dependency_lock=dependency_lock,
        validation_cases=tuple(dict(case) for case in (cap.validation_cases or [])),
        last_used_at=cap.last_used_at,
        use_count=cap.uses,
        success_count=cap.successes,
        failure_count=cap.failures,
        quality_score=float(proof_record.get("quality_score") or 0.0),
    )
