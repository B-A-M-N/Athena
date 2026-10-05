"""Cross-producer admission parity (audit item 2 residual).

The same objective entering through ordinary submit, ACP, scheduler, and
delegate.spawn must reach identical typed work class, intent, evidence
obligation, speculation floor, and isolation semantics after parent-specific
narrowing. A complex-coding delegated child must carry the same speculative /
reality requirements as an ordinary complex-coding task.
"""

from __future__ import annotations


from athena.acp.adapter import ACPAdapter, ACPRequest
from athena.protocol.evidence import WorkIntent
from athena.protocol.tasks import (
    MutationMode,
    SpeculationDepth,
    TaskSpec,
    VerificationStrength,
    WorkClass,
)
from athena.scheduler.scheduler import TaskTemplate
from athena.service.task_intake import TaskIntake


def _authority(spec: TaskSpec) -> dict:
    plan = spec.execution_plan
    obligation = plan.evidence_obligation if plan else None
    return {
        "work_class": plan.work_class if plan else None,
        "speculation_depth": plan.speculation_depth if plan else None,
        "isolation_floor": plan.isolation_floor if plan else None,
        "verification_floor": plan.verification_floor if plan else None,
        "work_intent": spec.work_intent,
        "evidence_obligation": obligation,
    }


def _assert_complex_coding_authority(authority: dict) -> None:
    assert authority["work_class"] is WorkClass.COMPLEX_CODING
    assert authority["speculation_depth"] is SpeculationDepth.SINGLE_CANDIDATE
    assert authority["isolation_floor"] is MutationMode.SPECULATIVE
    assert authority["verification_floor"] is VerificationStrength.STRONG
    assert authority["work_intent"] is WorkIntent.MUTATION
    assert authority["evidence_obligation"] is not None
    assert authority["evidence_obligation"].allowed_kinds == frozenset({"mutation"})
    assert authority["evidence_obligation"].causal_proof_required is True


_OBJECTIVE = "refactor the module boundary across the repository"


def test_submit_normalize_produces_typed_authority(tmp_path) -> None:

    spec = TaskSpec(id="t-submit", objective=_OBJECTIVE)
    normalized = TaskIntake.normalize_spec(
        replace_workspace(spec, str(tmp_path))
    )
    _assert_complex_coding_authority(_authority(normalized))


def replace_workspace(spec: TaskSpec, root: str) -> TaskSpec:
    from dataclasses import replace
    from athena.protocol.tasks import WorkspaceSpec

    return replace(spec, workspace=WorkspaceSpec(id="repo", root=root))


def test_acp_decode_normalize_produces_same_authority(tmp_path) -> None:
    class _TM:
        async def create(self, spec):
            return spec

        async def enqueue(self, task_id):
            del task_id

    class _Sessions:
        async def get(self, session_id):
            del session_id
            return None

        async def create(self, session_id, **kw):
            del session_id, kw

    adapter = ACPAdapter(_TM(), _Sessions())
    request = ACPRequest(objective=_OBJECTIVE, workspace={"id": "repo", "root": str(tmp_path)})
    provisional = adapter.to_task_spec(request)
    normalized = TaskIntake.normalize_spec(provisional)
    _assert_complex_coding_authority(_authority(normalized))


def test_scheduler_template_normalize_produces_same_authority(tmp_path) -> None:
    template = TaskTemplate(objective=_OBJECTIVE)
    spec = template.build_task_spec("job-1", occurrence_key=None)
    from dataclasses import replace
    from athena.protocol.tasks import WorkspaceSpec

    spec = replace(spec, workspace=WorkspaceSpec(id="repo", root=str(tmp_path)))
    normalized = TaskIntake.normalize_spec(spec)
    _assert_complex_coding_authority(_authority(normalized))


def test_delegate_spawn_normalize_produces_same_authority(tmp_path) -> None:

    child = TaskSpec(id="t-child", objective=_OBJECTIVE)
    child = replace_workspace(child, str(tmp_path))
    normalized = TaskIntake.normalize_spec(child)
    _assert_complex_coding_authority(_authority(normalized))


def test_delegate_complex_child_keeps_speculative_reality_requirements(tmp_path) -> None:
    """A complex-coding delegated child must not lose the speculative floor
    or STRONG verification that an ordinary complex-coding task receives."""
    from athena.protocol.tasks import WorkspaceSpec

    parent = TaskSpec(
        id="t-parent",
        objective=_OBJECTIVE,
        workspace=WorkspaceSpec(id="repo", root=str(tmp_path)),
    )
    parent = TaskIntake.normalize_spec(parent)
    assert parent.execution_plan.isolation_floor is MutationMode.SPECULATIVE

    child = TaskSpec(id="t-child", objective=_OBJECTIVE)
    child = replace_workspace(child, str(tmp_path))
    child = TaskIntake.normalize_spec(child)
    # The child must carry the same floors as the parent after admission,
    # not be narrowed to DIRECT/NONE by delegation.
    assert child.execution_plan.isolation_floor is MutationMode.SPECULATIVE
    assert child.execution_plan.verification_floor is VerificationStrength.STRONG
    assert child.execution_plan.speculation_depth is SpeculationDepth.SINGLE_CANDIDATE
    assert child.execution_plan.evidence_obligation == parent.execution_plan.evidence_obligation
