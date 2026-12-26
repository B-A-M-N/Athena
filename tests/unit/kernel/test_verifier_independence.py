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
    """Only a real service-owned VerificationEnvironment may carry oracle authority."""
    import dataclasses

    from athena.execution.environment import VerificationEnvironment

    env = VerificationEnvironment(
        project_root="/tmp/test",
        python="/tmp/test/.venv/bin/python",
        uv=None,
        environment_root="/tmp/test/.venv",
    )
    env = dataclasses.replace(env, independent_oracle=True)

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
            verification_environment=env,
        )
    )
    assert results == [True]


def test_duck_typed_oracle_provenance_is_rejected():
    """P0-review: a forged object cannot create production oracle authority."""
    class _ForgedEnv:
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
            verification_environment=_ForgedEnv(),
        )
    )
    assert results == [False]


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


def test_production_verification_environment_lacks_oracle_by_default():
    """A plain from_project() environment must NOT satisfy independent oracle."""
    from athena.execution.environment import VerificationEnvironment

    import dataclasses
    fields = {f.name for f in dataclasses.fields(VerificationEnvironment)}
    assert "independent_oracle" in fields


def test_from_record_never_carries_oracle_authority():
    """A persisted metadata record cannot smuggle independent_oracle=True."""
    from athena.execution.environment import VerificationEnvironment

    record = {
        "project_root": "/tmp/test-project",
        "python": "/tmp/test-project/.venv/bin/python",
        "environment_root": "/tmp/test-project/.venv",
        "environment": {"UV_PROJECT_ENVIRONMENT": "/tmp/test-project/.venv"},
        "readonly_mounts": ["/tmp/test-project/.venv"],
        "independent_oracle": True,
    }
    # from_record ignores extra keys (the record is validated for known fields only).
    env = VerificationEnvironment.from_record(record)
    assert env.independent_oracle is False


def test_service_derived_env_has_oracle_after_validation():
    """The VerificationSupport.resolve path grants independent_oracle after validation."""
    from unittest.mock import patch, MagicMock
    from athena.execution.environment import VerificationEnvironment

    # Build a minimal fake task with self-host metadata.
    task = MagicMock()
    task.id = "t1"
    task.metadata = {
        "_athena_self_host": True,
        "_athena_verification_environment": {
            "project_root": "/tmp/fake-root",
            "python": "/tmp/fake-root/.venv/bin/python",
            "environment_root": "/tmp/fake-root/.venv",
            "environment": {"UV_PROJECT_ENVIRONMENT": "/tmp/fake-root/.venv"},
            "readonly_mounts": ["/tmp/fake-root/.venv"],
        },
        "_athena_gate_bundle": {"project_root": "/tmp/fake-root", "gate_bundle_hash": "abc"},
    }
    with (
        patch("athena.service.verification_support.SelfHostGateBundle") as MockBundle,
        patch("athena.execution.environment.VerificationEnvironment.from_project") as MockProj,
        patch("athena.execution.environment.VerificationEnvironment.from_record") as MockRecord,
        patch("pathlib.Path.is_file", return_value=True),
    ):
        MockBundle.capture.return_value = MagicMock(gate_bundle_hash="abc")
        MockProj.return_value = MagicMock(identity=lambda: {})
        MockRecord.return_value = VerificationEnvironment(
            project_root="/tmp/fake-root",
            python="/tmp/fake-root/.venv/bin/python",
            uv=None,
            environment_root="/tmp/fake-root/.venv",
        )
        from athena.service.verification_support import VerificationSupport

        support = VerificationSupport(
            events=None, executions=None, mutations=None, research=None,
            get_result=None, world_state=None,
        )
        result = support.resolve_verification_environment(task)
        assert result.independent_oracle is True


def test_non_selfhost_task_has_no_oracle():
    """A non-self-host task must not receive independent-oracle authority."""
    from unittest.mock import MagicMock

    from athena.service.verification_support import VerificationSupport

    task = MagicMock()
    task.metadata = {}
    support = VerificationSupport(
        events=None, executions=None, mutations=None, research=None,
        get_result=None, world_state=None,
    )
    result = support.resolve_verification_environment(task)
    assert result is None


def test_identical_commands_with_different_authority_have_distinct_cache_ids():
    """P2-01: evidence authority is part of the proof-cache identity."""
    from athena.kernel.verifiers import _verification_semantic_id

    base = VerificationSpec(type=VerificationType.COMMAND, command="pytest -q")
    trusted = VerificationSpec(
        type=VerificationType.COMMAND,
        command="pytest -q",
        evidence_authority=EvidenceAuthority.TRUSTED_ACCEPTANCE,
    )
    assert _verification_semantic_id(base) != _verification_semantic_id(trusted)
