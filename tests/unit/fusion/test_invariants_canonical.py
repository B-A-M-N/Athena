"""Canonical invariant schema through Fusion and speculative completion (item 6)."""

from __future__ import annotations

import pytest

from athena.protocol.tasks import Criterion, VerificationSpec, VerificationType
from athena.fusion.invariants import InvariantProbeMechanism


def _canonical_criterion(command: str) -> Criterion:
    return Criterion(
        id="file-exists",
        description="the artifact exists",
        verification=VerificationSpec(type=VerificationType.COMMAND, command=f"test -f {command}"),
        required=True,
    )


async def test_canonical_criterion_builds_invariant_set(tmp_path):
    from types import SimpleNamespace

    branch = SimpleNamespace(
        base_workspace=SimpleNamespace(root=str(tmp_path / "base")),
        shadow_workspace=SimpleNamespace(root=str(tmp_path / "shadow")),
    )
    mechanism = InvariantProbeMechanism(dispatcher=None, world_state_store=None)
    specs = [
        {
            "id": "file-exists",
            "description": "the artifact exists",
            "command": f"test -f {tmp_path}/x",
        }
    ]
    invariant_set = await mechanism.build(specs, branch=branch, profile="autonomous", task_id="t1")
    assert invariant_set is not None


async def test_legacy_command_spec_translates_to_canonical(tmp_path):
    from types import SimpleNamespace

    branch = SimpleNamespace(
        base_workspace=SimpleNamespace(root=str(tmp_path / "base")),
        shadow_workspace=SimpleNamespace(root=str(tmp_path / "shadow")),
    )
    mechanism = InvariantProbeMechanism(dispatcher=None, world_state_store=None)
    specs = [{"description": "artifact exists", "command": "true"}]
    invariant_set = await mechanism.build(specs, branch=branch, profile="autonomous", task_id="t1")
    assert invariant_set is not None


async def test_arbitrary_python_probe_rejected():
    mechanism = InvariantProbeMechanism(dispatcher=None, world_state_store=None)
    with pytest.raises(ValueError, match="declarative verification specs"):
        await mechanism.build([{"probe": "print('hello')"}], task_id="t1")


async def test_capability_check_probe_dispatches():
    from types import SimpleNamespace

    class D:
        def __init__(self):
            self.requests = []

        async def dispatch(self, request, **kw):
            self.requests.append(request)
            return SimpleNamespace(status=SimpleNamespace(value="ok"), output="", error=None)

    d = D()
    mechanism = InvariantProbeMechanism(dispatcher=d, world_state_store=None)
    branch = SimpleNamespace(shadow_workspace=SimpleNamespace(root="/tmp"))
    specs = [
        {
            "id": "cap-ok",
            "description": "capability check",
            "verification": {
                "type": "capability_check",
                "capability": "health",
            },
        }
    ]
    invariant_set = await mechanism.build(specs, branch=branch, profile="autonomous", task_id="t1")
    assert invariant_set is not None
