"""Obligation independence classification and coverage projection.

Extracted from `VerificationPlanner.plan` into
`athena.verification.objective_obligations`.  The labels decide which
obligations block coverage, so each branch is pinned here — in particular
that a *declared* criterion is accepted at face value while only `unproven`
blocks, and that impacted tests are supporting resources rather than proof.
"""

from __future__ import annotations

from athena.protocol.tasks import (
    Criterion,
    TaskSpec,
    VerificationSpec,
    VerificationType,
)
from athena.verification.objective_obligations import (
    UNPROVEN,
    criterion_independence,
    project_objective_obligations,
)


def _criterion(**overrides) -> Criterion:
    base = {
        "id": "c1",
        "description": "tests pass",
        "required": True,
        "verification": VerificationSpec(type=VerificationType.COMMAND, command="pytest -q"),
    }
    base.update(overrides)
    return Criterion(**base)


class TestCriterionIndependence:
    def test_required_external_evidence_is_strongest(self):
        assert criterion_independence(_criterion(evidence_required=True)) == "independent_external"

    def test_command_text_never_grants_trust(self):
        """Typed provenance, not command wording, is the only trust authority."""
        for command in ("pytest --hidden", "make acceptance", "npm run release"):
            criterion = _criterion(
                verification=VerificationSpec(type=VerificationType.COMMAND, command=command)
            )
            assert criterion_independence(criterion) == "declared", command

    def test_manual_criterion_is_unproven(self):
        criterion = _criterion(verification=VerificationSpec(type=VerificationType.MANUAL))
        assert criterion_independence(criterion) == UNPROVEN

    def test_plain_command_is_declared_not_unproven(self):
        """A declared criterion is accepted at face value; it does not block."""
        assert criterion_independence(_criterion()) == "declared"


class TestProjectObjectiveObligations:
    def _task(self, *criteria: Criterion) -> TaskSpec:
        return TaskSpec(id="t1", objective="o", acceptance_criteria=list(criteria))

    def _manual(self, **overrides) -> Criterion:
        return _criterion(
            verification=VerificationSpec(type=VerificationType.MANUAL),
            **overrides,
        )

    def test_only_required_criteria_become_obligations(self):
        task = self._task(
            _criterion(id="required-one"), _criterion(id="optional-one", required=False)
        )
        obligations, _uncovered = project_objective_obligations(task, ())
        assert [o["obligation_id"] for o in obligations] == ["required-one"]

    def test_manual_requirement_is_reported_uncovered(self):
        _obligations, uncovered = project_objective_obligations(self._task(self._manual()), ())
        assert uncovered == ("c1",)

    def test_declared_requirement_is_covered(self):
        _obligations, uncovered = project_objective_obligations(self._task(_criterion()), ())
        assert uncovered == ()

    def test_impacted_tests_are_supporting_resources_not_proof(self):
        """Impacted tests explain a probe; they never satisfy an obligation."""
        obligations, uncovered = project_objective_obligations(
            self._task(self._manual(id="needs-human")), ("tests/test_a.py",)
        )
        assert obligations[0]["supporting_project_tests"] == ["tests/test_a.py"]
        assert uncovered == ("needs-human",)

    def test_no_criteria_means_no_obligations(self):
        obligations, uncovered = project_objective_obligations(self._task(), ())
        assert obligations == ()
        assert uncovered == ()

    def test_proof_ids_reference_the_criterion_itself(self):
        obligations, _ = project_objective_obligations(self._task(_criterion()), ())
        assert obligations[0]["proof_ids"] == ["c1"]


def test_capability_availability_cannot_satisfy_external_action_obligation():
    """P1-06: registration/availability is not proof of invocation or effect."""
    from athena.kernel.verifiers import _CapabilityCheckVerifier
    from athena.protocol.tasks import (
        TaskSpec,
        VerificationSpec,
        VerificationType,
    )

    class _AvailableFabric:
        def has(self, capability_id, **scope):
            return True

    verifier = _CapabilityCheckVerifier(_AvailableFabric())
    task = TaskSpec(id="task-availability", objective="do external work")
    spec = VerificationSpec(
        type=VerificationType.CAPABILITY_CHECK,
        capability="external.send",
    )

    # Availability check passes, but the obligation requires external proof.
    import asyncio

    available = asyncio.run(verifier.verify_one(task, spec))
    assert available is True

    from athena.protocol.evidence import EvidenceObligation

    obligation = EvidenceObligation(
        allowed_kinds=frozenset({"external_action"}),
        external_receipt_required=True,
    )
    assert not obligation.satisfied_by(())
