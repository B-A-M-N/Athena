"""P2-P3: adversarial development-loop integration test.

A task implements a service behavior, produces green producer-side unit
tests, then an independent client exposes the wrong outcome. The typed
evidence obligation must block COMPLETE until the correction re-verifies
under the real contract, proving green producer tests alone cannot certify
the outcome.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from athena.protocol.evidence import EvidenceObligation
from athena.protocol.tasks import (
    Criterion,
    TaskSpec,
    TaskStatus,
    VerificationSpec,
    VerificationType,
)
from athena.kernel.termination import TerminationEvaluator


def _wrong_implementation_response() -> SimpleNamespace:
    return SimpleNamespace(
        blocks=(),
        finish_reason="stop",
    )


@pytest.mark.asyncio
async def test_wrong_implementation_with_green_producer_tests_cannot_complete():
    """Green producer assertions must not satisfy an independent-oracle criterion."""
    task = TaskSpec(
        id="task-dev-loop",
        objective="implement get_status returning ready=true when service is ready",
        acceptance_criteria=(
            Criterion(
                id="independent_client_status",
                description="independent client observes ready=true",
                verification=VerificationSpec(
                    type=VerificationType.COMMAND,
                    command="python independent_client.py",
                ),
            ),
        ),
    )
    evaluator = TerminationEvaluator(
        acceptance_verifier=None,  # no oracle bound: must fail closed
    )
    decision = await evaluator.evaluate(
        task,
        _wrong_implementation_response(),
        iterations=1,
    )
    assert decision.terminal is True
    assert decision.status is not TaskStatus.COMPLETE
    assert "claimed completion with unverified criteria" in decision.reason
    assert decision.unresolved == ("independent_client_status",)


def test_typed_obligation_rejects_producer_side_mutation_evidence_for_external_contract():
    """Mutation evidence alone cannot satisfy an external_action obligation."""
    obligation = EvidenceObligation(
        allowed_kinds=frozenset({"external_action"}),
        external_receipt_required=True,
    )
    # Green local mutation proof from the implementation side.
    producer_green_proof = SimpleNamespace(
        kind="mutation", mutation_ref="local-green-test-passed", external_receipt=None
    )
    assert not obligation.satisfied_by([producer_green_proof])

    # Only real external receipt evidence qualifies.
    client_observation = SimpleNamespace(
        kind="external_action",
        mutation_ref=None,
        external_receipt="receipt-independent-client-ok",
    )
    assert obligation.satisfied_by([client_observation])
