"""AVI-R92-016-U1: the structured execution-proposal projection.

The terminal result surfaced by ``GET /v1/tasks/{id}/result`` carries the
model's own structured proposal on the documented ``proposal`` field
(AVI-R84-015 transport) when — and only when — the model emitted a
well-formed proposal line. Malformed or absent output never invents one.
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))

from athena.protocol.tasks import TaskResult, TaskStatus  # noqa: E402
from athena.service.task_observation import TaskObservationService  # noqa: E402
from athena.tasks.proposal_projection import (  # noqa: E402
    extract_execution_proposal,
    extract_proposal,
    extract_research_proposal,
)

VALID_LINE = (
    '{"kind":"athena-execution-proposal","version":1,"projectId":"p",'
    '"intent":"build","objective":"o","proposalId":"prop-1"}'
)


def _observation_with(text: str):
    class FakeApi:
        async def get_result(self, task_id):
            return TaskResult(task_id=task_id, status=TaskStatus.COMPLETE, summary="s")

    class FakeEvents:
        async def list_for_task(self, task_id):
            return [{"payload": {"type": "TaskMessage", "text": text}}]

    return TaskObservationService(
        task_store=None,
        task_api=FakeApi(),
        schedule_store=None,
        workflow_store=None,
        default_workspace=None,
        cache_namespace="user",
        sessions=None,
        browser=None,
        event_store=FakeEvents(),
    )


def test_extracts_the_last_valid_proposal_line():
    events = [
        {"payload": {"type": "TaskMessage", "text": "intermediate thought"}},
        {"payload": {"type": "TaskMessage", "text": f"work done\n{VALID_LINE}"}},
    ]
    proposal = extract_execution_proposal(events)
    assert proposal is not None
    assert proposal["proposalId"] == "prop-1"
    assert proposal["kind"] == "athena-execution-proposal"


def test_malformed_output_never_invents_a_proposal():
    assert extract_execution_proposal([{"payload": {"type": "TaskMessage", "text": "no proposal"}}]) is None
    assert extract_execution_proposal([{"payload": {"type": "TaskMessage", "text": '{"kind":"wrong-kind"}'}}]) is None
    assert extract_execution_proposal([]) is None
    assert extract_execution_proposal(None) is None
    assert extract_execution_proposal("plain string with no json") is None



def test_result_projection_attaches_proposal_and_preserves_fields():
    service = _observation_with(f"summary text\n{VALID_LINE}")
    result = asyncio.run(service.get_result("task-1"))
    assert result.summary == "s"
    assert result.task_id == "task-1"
    assert result.status == TaskStatus.COMPLETE
    assert result.proposal["proposalId"] == "prop-1"


def test_result_projection_without_proposal_leaves_field_absent():
    service = _observation_with("a plain summary")
    result = asyncio.run(service.get_result("task-1"))
    assert result.summary == "s"
    assert not hasattr(result, "proposal") or result.proposal is None


RESEARCH_LINE = (
    '{"kind":"athena-research-proposal","version":1,"projectId":"p",'
    '"proposalId":"prop_res_1","workScope":"investigate","detail":"comprehensive",'
    '"effort":"high","writeFormat":"design","objective":"Investigate root causes",'
    '"attachPaths":["packages/core/src/chat/service.ts"]}'
)


def test_research_projection_extracts_last_valid_line():
    assert extract_research_proposal([RESEARCH_LINE])["proposalId"] == "prop_res_1"


def test_research_projection_ignores_execution_kind():
    assert extract_research_proposal([VALID_LINE]) is None


def test_research_projection_malformed_is_none():
    # Field validation (workScope etc.) is Aviarchy's parser authority;
    # the extractor only requires the documented kind + JSON shape.
    assert extract_research_proposal(["no proposal here"]) is None
    assert extract_research_proposal(["{not json"]) is None
    assert extract_research_proposal(None) is None


def test_observation_service_projects_research_proposal_end_to_end():
    service = _observation_with(f"analysis text\n{RESEARCH_LINE}")
    result = asyncio.run(service.get_result("task-1"))
    assert result.proposal["kind"] == "athena-research-proposal"
    assert result.proposal["proposalId"] == "prop_res_1"


def test_observation_service_last_proposal_kind_wins():
    # The model ended its turn with a research proposal after an execution
    # proposal: the LAST well-formed proposal line is authoritative.
    events = [
        {"payload": {"type": "TaskMessage", "text": VALID_LINE}},
        {"payload": {"type": "TaskMessage", "text": RESEARCH_LINE}},
    ]
    proposal = extract_proposal(events)
    assert proposal is not None
    assert proposal["kind"] == "athena-research-proposal"


def test_projection_is_best_effort_against_event_store_failures():
    class FakeApi:
        async def get_result(self, task_id):
            return TaskResult(task_id=task_id, status=TaskStatus.COMPLETE, summary="s")

    class FailingEvents:
        async def list_for_task(self, task_id):
            raise RuntimeError("event store down")

    service = TaskObservationService(
        task_store=None, task_api=FakeApi(), schedule_store=None, workflow_store=None,
        default_workspace=None, cache_namespace="u", sessions=None, browser=None,
        event_store=FailingEvents(),
    )
    result = asyncio.run(service.get_result("task-1"))
    assert result.summary == "s"
    assert not hasattr(result, "proposal") or result.proposal is None
