"""Admission-time resolution of referential continuations into typed work."""

from __future__ import annotations

from typing import Any

from athena.protocol.errors import AthenaError
from athena.protocol.evidence import CompletionProofMode, EvidenceObligation, WorkIntent
from athena.service.evidence_obligation import merge_evidence_obligations  # noqa: E501

__all__ = [
    "ContinuationUnavailable",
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

    if task_manager is None:
        # P0-02: no authority means no history. For a continuation prompt
        # that is a fail-closed condition; for a non-continuation prompt
        # there is nothing to resolve.
        from athena.strategy import resolve_turn_intent

        if resolve_turn_intent(prompt).kind == "continuation":
            raise ContinuationUnavailable(
                "continuation admission requires an explicit task-history authority"
            )
        return None, None
    if not callable(getattr(task_manager, "list_by_session", None)):
        raise ContinuationUnavailable(
            "task-history dependency does not expose list_by_session; "
            "continuation admission cannot safely derive intent or evidence floor"
        )
    try:
        prior = await task_manager.list_by_session(session_id)
    except Exception as exc:
        raise ContinuationUnavailable(
            "session-history retrieval failed; continuation admission cannot "
            "safely derive intent or evidence floor"
        ) from exc

    # Detect continuation intent independently of predecessor shape. A
    # continuation with no resolvable referent must never silently become a
    # new observation task.
    from athena.strategy import resolve_turn_intent

    is_continuation = resolve_turn_intent(prompt).kind == "continuation"
    intent = resolve_continuation_intent(prompt, prior or [])
    if intent is None:
        if is_continuation:
            # P1-03: a continuation prompt must not silently degrade to
            # OBSERVATION when no action-shaped predecessor exists (e.g. a
            # session containing only response-shaped work).
            raise ContinuationUnavailable(
                "continuation prompt has no resolvable action-shaped predecessor"
            )
        return None, None
    predecessor = next(
        (t for t in reversed(prior or []) if _task_intent(t) == intent),
        None,
    )
    if predecessor is not None:
        obligation = predecessor_obligation(predecessor)
        derived = EvidenceObligation(
            allowed_kinds=frozenset({intent.value}),
            causal_proof_required=_is_action_intent(intent),
            external_receipt_required=(intent is WorkIntent.EXTERNAL_ACTION),
            completion_proof_mode=CompletionProofMode.EVIDENCE_REQUIRED
            if _is_action_intent(intent)
            else CompletionProofMode.STATE_OR_EVIDENCE,
        )
        merged = merge_evidence_obligations(derived, obligation)
        if merged is None:
            raise ContinuationUnavailable("continuation obligation merge produced no proof contract")
        return intent, merged
    raise ContinuationUnavailable(
        f"continuation references action intent {intent.value} "
        "but no durable predecessor task was found in session"
    )
