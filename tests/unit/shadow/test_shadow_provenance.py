"""Shadow requests preserve internal orchestration provenance."""

from athena.protocol.capabilities import (
    CapabilityRequest,
    CapabilityRequestOrigin,
    CapabilityResult,
    CapabilityResultStatus,
)
from athena.protocol.tasks import WorkspaceSpec
from athena.shadow.engine import ShadowBranch, ShadowEngine
from athena.execution.environment_passport import EnvironmentPassport


class _RecordingDispatcher:
    def __init__(self) -> None:
        self.requests: list[CapabilityRequest] = []

    async def dispatch(self, request, *, workspace, profile=None):
        self.requests.append(request)
        return CapabilityResult(
            request.call_id,
            request.capability_id,
            CapabilityResultStatus.OK,
            output="ok",
        )


async def test_shadow_proposal_is_trusted_orchestration_not_model_repair():
    dispatcher = _RecordingDispatcher()
    engine = ShadowEngine(dispatcher=dispatcher, state_root="/tmp/test-shadow-provenance")
    branch = ShadowBranch(
        id="branch-1",
        task_id="task-1",
        base_workspace=WorkspaceSpec(id="base", root="/tmp/base"),
        shadow_workspace=WorkspaceSpec(id="shadow", root="/tmp/shadow"),
        proposal=[{"capability_id": "fs", "arguments": {"operation": "read"}}],
        environment_passport=EnvironmentPassport(
            candidate_id="branch-1",
            snapshot_generation="source-1",
            execution_backend="shadow",
            toolchains={"python": "test"},
            required_toolchains=(),
            dependency_locks={},
            dependency_environment={"status": "not_required"},
            git={},
            permitted_external_services=(),
            available=True,
            remediation="",
        ),
    )

    result = await engine.execute_branch(branch, profile="autonomous")

    assert result.status == "EXECUTING"
    assert len(dispatcher.requests) == 1
    assert dispatcher.requests[0].origin == CapabilityRequestOrigin.TRUSTED_ORCHESTRATION
