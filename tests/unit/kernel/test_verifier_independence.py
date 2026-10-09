"""F4: independent-oracle requirements cannot be satisfied by producer-channel evidence."""

from athena.kernel.verifiers import CompositeVerifier
from athena.protocol.tasks import (
    Criterion,
    VerificationSpec,
    VerificationType,
    VerificationIndependence,
    EvidenceAuthority,
    TaskSpec,
    WorkspaceSpec,
)


def _criterion(independence: str | VerificationIndependence) -> Criterion:
    required = (
        independence if isinstance(independence, VerificationIndependence)
        else VerificationIndependence(independence)
    )
    return Criterion(
        id="c1",
        description="must verify independently",
        verification=VerificationSpec(
            type=VerificationType.COMMAND,
            command="true",
            required_independence=required,
            evidence_authority=EvidenceAuthority.PROJECT_DERIVED,
        ),
    )


def _task(backend: str) -> TaskSpec:
    return TaskSpec(
        id="t1",
        objective="do work",
        workspace=WorkspaceSpec(
            id="w", root="/tmp/nonexistent-workspace", execution_backend=backend
        ),
    )


class _Env:
    def __init__(self, backend: str) -> None:
        self.backend = backend


def test_independent_oracle_rejects_missing_verification_environment():
    verifier = CompositeVerifier(dispatcher=object())
    import asyncio

    results = asyncio.run(verifier.verify(_task("local"), (_criterion("INDEPENDENT_ORACLE"),)))
    assert results == [False]


def test_independent_oracle_rejects_same_environment_identity():
    verifier = CompositeVerifier(dispatcher=object())
    import asyncio

    results = asyncio.run(
        verifier.verify(
            _task("local"),
            (_criterion("INDEPENDENT_ORACLE"),),
            verification_environment=_Env("local"),
        )
    )
    assert results == [False]


def test_independent_oracle_accepts_trusted_provenance():
    class _TrustedEnv:
        independent_oracle = True

    class _AlwaysTrueVerifier:
        _dispatcher = None

        async def verify_one(self, task, spec, *, verification_environment=None):
            return True

    verifier = CompositeVerifier()
    verifier._command = _AlwaysTrueVerifier()
    import asyncio

    results = asyncio.run(
        verifier.verify(
            _task("local"),
            (_criterion("INDEPENDENT_ORACLE"),),
            verification_environment=_TrustedEnv(),
        )
    )
    assert results == [True]


def test_independent_oracle_rejects_different_label_without_provenance():
    """P1-02: a different backend label alone is not mechanism separation."""
    class _AlwaysTrueVerifier:
        _dispatcher = None

    verifier = CompositeVerifier()
    verifier._command = _AlwaysTrueVerifier()
    import asyncio

    results = asyncio.run(
        verifier.verify(
            _task("local"),
            (_criterion("INDEPENDENT_ORACLE"),),
            verification_environment=_Env("container"),
        )
    )
    assert results == [False]


def test_unknown_independence_value_fails_closed():
    class _AlwaysTrueVerifier:
        _dispatcher = None

    verifier = CompositeVerifier()
    verifier._command = _AlwaysTrueVerifier()
    spec = _criterion("NONE").verification
    object.__setattr__(spec, "required_independence", "STRONG")  # type: ignore[arg-type]
    from athena.kernel.verification_independence import _independence_satisfied

    assert _independence_satisfied(spec, _task("local"), None, "c1") is False


def test_none_independence_uses_producer_channel_normally():
    class _AlwaysTrueVerifier:
        _dispatcher = None

        async def verify_one(self, task, spec, *, verification_environment=None):
            return True

    verifier = CompositeVerifier()
    verifier._command = _AlwaysTrueVerifier()
    import asyncio

    results = asyncio.run(
        verifier.verify(
            _task("local"), (_criterion("NONE"),), verification_environment=_Env("local")
        )
    )
    assert results == [True]


def test_identical_commands_with_different_independence_have_distinct_cache_ids():
    """P1-02: assurance floor is part of the proof-cache identity."""
    from athena.kernel.verifiers import _verification_semantic_id

    base = VerificationSpec(type=VerificationType.COMMAND, command="pytest -q")
    independent = VerificationSpec(
        type=VerificationType.COMMAND,
        command="pytest -q",
        required_independence=VerificationIndependence.INDEPENDENT_ORACLE,
    )
    assert _verification_semantic_id(base) != _verification_semantic_id(independent)
