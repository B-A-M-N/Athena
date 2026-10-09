"""Adversarial classification evidence (audit item 17).

A lexical admission miss must not downgrade a genuinely mutation-heavy
operation. Runtime escalation records actual resolved effects regardless of
objective prose, including non-English and unusually worded objectives.
"""

from __future__ import annotations

from pathlib import Path

from athena.capabilities.dispatcher import CapabilityDispatcher
from athena.capabilities.fs import FilesystemCapability
from athena.capabilities.prepared import PreparedCapabilityCall
from athena.capabilities.registry import CapabilityRegistry
from athena.capabilities.runtime_escalation import ComplexityFacts, ComplexityLedger
from athena.policy.engine import PolicyEngine
from athena.protocol.capabilities import (
    CapabilityRequest,
    CapabilityRequestOrigin,
)
from athena.protocol.tasks import WorkspaceSpec
from athena.service.work_classification import WorkClass, decide_speculation


def _ws(tmp_path: Path) -> WorkspaceSpec:
    return WorkspaceSpec(id="project", root=str(tmp_path))


def _fs_call(tmp_path: Path, call_id: str = "call-1") -> PreparedCapabilityCall:
    registry = CapabilityRegistry()
    registry.register(FilesystemCapability())
    dispatcher = CapabilityDispatcher(registry, PolicyEngine(profile="offline"))
    request = CapabilityRequest(
        capability_id="fs",
        arguments={"operation": "write", "path": str(tmp_path / "x.txt"), "content": "hi"},
        task_id="task-adversarial",
        call_id=call_id,
        origin=CapabilityRequestOrigin.MODEL,
    )
    from athena.capabilities.dispatch_mechanisms import DispatchRepair

    prepared = (
        DispatchRepair(dispatcher).prepare_one.__wrapped__(dispatcher, request, _ws(tmp_path))
        if hasattr(DispatchRepair(dispatcher).prepare_one, "__wrapped__")
        else None
    )
    if prepared is None:
        # Build the prepared call directly for the escalation record boundary.
        from athena.capabilities.prepared import PreparedCapabilityCall as P

        executor = registry.executor_for("fs")
        effects = dispatcher._resolve_effects_for(executor.descriptor, request.arguments)
        prepared = P(
            request=request,
            workspace=_ws(tmp_path),
            executor=executor,
            effects=tuple(effects),
        )
    return prepared


def test_non_english_mutation_objective_is_lexically_non_coding():
    """The lexical classifier can miss non-English mutation work."""
    decision = decide_speculation("写文件到工作区")
    assert decision.work_class is WorkClass.NON_CODING


def test_runtime_effects_still_escalate_mutation_work():
    """Actual resolved effects, not prose, drive runtime complexity."""
    import asyncio
    import tempfile

    with tempfile.TemporaryDirectory() as tmp:
        tmp_path = Path(tmp)
        prepared = asyncio.run(_async_prepare(tmp_path))
        ledger = ComplexityLedger()
        # A single mutation is not yet complex by design; two mutations (or a
        # mutation plus execute) cross the runtime escalation floor.
        ledger.record_prepared(prepared)
        result = ledger.record_prepared(prepared)
        assert ledger.is_complex("task-adversarial") is True
        assert result is not None


async def _async_prepare(tmp_path: Path) -> PreparedCapabilityCall:
    from athena.capabilities.dispatch_mechanisms import DispatchRepair

    registry = CapabilityRegistry()
    registry.register(FilesystemCapability())
    dispatcher = CapabilityDispatcher(registry, PolicyEngine(profile="offline"))
    request = CapabilityRequest(
        capability_id="fs",
        arguments={
            "operation": "write",
            "path": str(tmp_path / "x.txt"),
            "content": "hi",
        },
        task_id="task-adversarial",
        call_id="call-1",
        origin=CapabilityRequestOrigin.MODEL,
    )
    prepared = await DispatchRepair(dispatcher).prepare_one(request, _ws(tmp_path))
    return prepared


def test_complexity_facts_record_actual_effects():
    facts = ComplexityFacts()
    assert facts.mutation_count == 0
    ledger = ComplexityLedger()
    assert ledger.is_complex("missing-task") is False


def test_quoted_mutation_words_do_not_authorize_effects():
    """F1: mutation verbs inside quotes are content, not directives."""
    from athena.protocol.admission_intent import resolve_admission_intent

    intent = resolve_admission_intent(
        'The error says "fix the parser" but do not edit anything.'
    )
    assert intent.mutation_authorized is False


def test_read_only_suppresses_mutation():
    from athena.protocol.admission_intent import resolve_admission_intent

    intent = resolve_admission_intent("Audit the repo; read-only.")
    assert intent.mutation_authorized is False


def test_without_editing_suppresses_mutation():
    from athena.protocol.admission_intent import resolve_admission_intent

    intent = resolve_admission_intent("Explain how I should fix this without editing.")
    assert intent.mutation_authorized is False


def test_corrective_downgrade_requires_no_effect_receipts():
    """F1: a persisted complex-coding plan may be corrected down only when
    no effect-bearing receipts exist and a newer admission interpretation
    proves the old classification was a false positive."""
    from athena.service.plan_reconciliation import merge_plans_monotonic
    from athena.protocol.tasks import TaskExecutionPlan, WorkClass as ProtocolWorkClass, \
        SpeculationDepth as ProtocolSpeculationDepth, MutationMode, VerificationStrength
    from athena.protocol.evidence import WorkIntent

    persisted = TaskExecutionPlan(
        work_class=ProtocolWorkClass.COMPLEX_CODING,
        speculation_depth=ProtocolSpeculationDepth.SINGLE_CANDIDATE,
        isolation_floor=MutationMode.SPECULATIVE,
        verification_floor=VerificationStrength.STRONG,
        work_intent=WorkIntent.MUTATION,
        admission_intent_version=1,
    )
    derived = TaskExecutionPlan(
        work_class=ProtocolWorkClass.NON_CODING,
        speculation_depth=ProtocolSpeculationDepth.NONE,
        isolation_floor=MutationMode.DIRECT,
        verification_floor=VerificationStrength.NONE,
        work_intent=WorkIntent.OBSERVATION,
    )
    # Corrective downgrade allowed: proven no effect receipts, newer version
    result = merge_plans_monotonic(persisted, derived, current_admission_version=2, has_effect_receipts=False)
    assert result.work_class is ProtocolWorkClass.NON_CODING
    # P1-05: unknown receipt state never authorizes downgrade.
    result_unknown = merge_plans_monotonic(persisted, derived, current_admission_version=2, has_effect_receipts=None)
    assert result_unknown.work_class is ProtocolWorkClass.COMPLEX_CODING
    # Monotonic rule preserved when effect receipts exist
    result2 = merge_plans_monotonic(persisted, derived, current_admission_version=2, has_effect_receipts=True)
    assert result2.work_class is ProtocolWorkClass.COMPLEX_CODING
    # Monotonic rule preserved when version matches (no newer interpretation)
    result3 = merge_plans_monotonic(persisted, derived, current_admission_version=None)
    assert result3.work_class is ProtocolWorkClass.COMPLEX_CODING


def test_do_not_modify_the_code_suppresses_mutation():
    """F1: broad-scope 'do not modify the code' is a global negation."""
    from athena.protocol.admission_intent import resolve_admission_intent

    intent = resolve_admission_intent("Do not modify the code; explain what to change")
    assert intent.mutation_authorized is False


def test_make_no_changes_suppresses_mutation():
    from athena.protocol.admission_intent import resolve_admission_intent

    intent = resolve_admission_intent("Make no changes to the repository")
    assert intent.mutation_authorized is False


