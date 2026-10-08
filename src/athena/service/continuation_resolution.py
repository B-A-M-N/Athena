"""Admission-time resolution of referential continuations into typed work."""

from __future__ import annotations

from typing import Any

from athena.protocol.errors import AthenaError
from athena.protocol.evidence import CompletionProofMode, EvidenceObligation, WorkIntent

__all__ = [
    "ContinuationUnavailable",
    "merge_obligations_monotonic",
    "resolve_continuation_contract",
    "resolve_continuation_intent",
]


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
        return {
            CompletionProofMode.STATE_OR_EVIDENCE: 0,
            CompletionProofMode.EVIDENCE_REQUIRED: 1,
        }.get(mode, 1)

    return EvidenceObligation(
        allowed_kinds=derived.allowed_kinds | predecessor.allowed_kinds,
        required_resource_ids=tuple(
            dict.fromkeys((*derived.required_resource_ids, *predecessor.required_resource_ids))
        ),
        causal_proof_required=(derived.causal_proof_required or predecessor.causal_proof_required),
        external_receipt_required=(
            derived.external_receipt_required or predecessor.external_receipt_required
        ),
        unsatisfiable=(derived.unsatisfiable or predecessor.unsatisfiable),
        completion_proof_mode=(
            derived.completion_proof_mode
            if _mode_order(derived.completion_proof_mode)
            >= _mode_order(predecessor.completion_proof_mode)
            else predecessor.completion_proof_mode
        ),
    )


class ContinuationUnavailable(AthenaError):
    """Retrieval/predecessor uncertainty prevents safe continuation admission."""

    code = "continuation_unavailable"


def _is_action_intent(intent: WorkIntent) -> bool:
    return intent in {WorkIntent.EXECUTION, WorkIntent.MUTATION, WorkIntent.EXTERNAL_ACTION}


async def resolve_continuation_contract(
    task_manager: Any,
    session_id: str,
    prompt: str,
) -> tuple[WorkIntent | None, EvidenceObligation | None]:
    """Resolve continuation intent and obligation, failing closed on uncertainty.

    F2: retrieval failure or a missing action-shaped predecessor must not
    silently weaken the governing work intent to OBSERVATION.
    """

    try:
        prior = await task_manager.list_by_session(session_id) if task_manager is not None else []
    except AttributeError:
        # Task-manager port not wired (interface-only admission path).
        prior = []
    except Exception as exc:
        raise ContinuationUnavailable(
            "session-history retrieval failed; continuation admission cannot "
            "safely derive intent or evidence floor"
        ) from exc

    intent = resolve_continuation_intent(prompt, prior or [])
    if intent is None:
        return None, None
    predecessor = next(
        (t for t in reversed(prior or []) if getattr(t, "work_intent", None) == intent),
        None,
    )
    if predecessor is not None:
        return intent, predecessor_obligation(predecessor)
    if _is_action_intent(intent):
        raise ContinuationUnavailable(
            f"continuation references action intent {intent.value} "
            "but no durable predecessor task was found in session"
        )
    return intent, None
