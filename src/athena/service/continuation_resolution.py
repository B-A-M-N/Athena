"""Admission-time resolution of referential continuations into typed work."""

from __future__ import annotations

from typing import Any

from athena.protocol.evidence import CompletionProofMode, EvidenceObligation, WorkIntent

__all__ = ["merge_obligations_monotonic", "resolve_continuation_intent"]


def _action_intents() -> frozenset[WorkIntent]:
    return frozenset(
        {
            WorkIntent.EXECUTION,
            WorkIntent.MUTATION,
            WorkIntent.EXTERNAL_ACTION,
        }
    )


def resolve_continuation_intent(prompt: str, prior: list[Any]) -> WorkIntent | None:
    """Return the referenced action-shaped intent for a continuation prompt.

    ``prior`` is a chronological list of session tasks. The last prior
    action-shaped task is the referenced work. Unrelated sessions are never
    consulted.
    """
    from athena.strategy import resolve_turn_intent

    if resolve_turn_intent(prompt).kind != "continuation":
        return None
    for task in reversed(prior):
        intent = _task_intent(task)
        if intent in _action_intents():
            return intent
    return None


def _task_intent(task: Any) -> WorkIntent | None:
    intent = getattr(task, "work_intent", None)
    if intent is not None:
        return intent
    from athena.service.task_intake import _work_intent_for

    return _work_intent_for(getattr(task, "objective", "") or "")


def predecessor_obligation(task: Any) -> EvidenceObligation | None:
    """Return the typed evidence obligation of the predecessor task."""
    plan = getattr(task, "execution_plan", None)
    if plan is not None and getattr(plan, "evidence_obligation", None) is not None:
        return plan.evidence_obligation
    intent = _task_intent(task)
    if intent is None:
        return None
    return EvidenceObligation(
        allowed_kinds=frozenset({intent.value}),
        causal_proof_required=True,
    )


def merge_obligations_monotonic(
    derived: EvidenceObligation,
    predecessor: EvidenceObligation,
) -> EvidenceObligation:
    """Merge the predecessor's proof contract without weakening either side."""

    def _mode_order(mode: CompletionProofMode) -> int:
        return {CompletionProofMode.STATE_OR_EVIDENCE: 0,
                CompletionProofMode.EVIDENCE_REQUIRED: 1}.get(mode, 1)

    return EvidenceObligation(
        allowed_kinds=derived.allowed_kinds | predecessor.allowed_kinds,
        required_resource_ids=tuple(
            dict.fromkeys((*derived.required_resource_ids, *predecessor.required_resource_ids))
        ),
        causal_proof_required=(
            derived.causal_proof_required or predecessor.causal_proof_required
        ),
        external_receipt_required=(
            derived.external_receipt_required or predecessor.external_receipt_required
        ),
        unsatisfiable=(derived.unsatisfiable or predecessor.unsatisfiable),
        completion_proof_mode=(
            derived.completion_proof_mode
            if _mode_order(derived.completion_proof_mode) >= _mode_order(predecessor.completion_proof_mode)
            else predecessor.completion_proof_mode
        ),
    )
