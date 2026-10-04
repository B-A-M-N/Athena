from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from athena.capabilities.research import ResearchCapability
from athena.protocol.capabilities import CapabilityRequest, CapabilityResultStatus
from athena.research.policy import SourcePolicy


class _DiscoveryProvider:
    id = "stub"

    def __init__(self, candidates):
        self._candidates = candidates

    async def discover(self, *, query, limit, **kwargs):
        return [
            {"uri": uri, "title": uri, "source_type": "web"} for uri in self._candidates[:limit]
        ]


class _Store:
    async def save_gap(self, gap):
        return gap

    async def list_gaps(self, *, task_id, limit):
        return []

    async def list_sources(self, *, task_id=None, project_id=None, limit=200, **kwargs):
        return []

    async def list_evidence(self, *args, **kwargs):
        return []


class _InferenceSentinel:
    def __call__(self, *args, **kwargs):
        raise AssertionError("research must not invoke a model")


@pytest.mark.asyncio
async def test_research_run_does_not_invoke_model_or_execute_generated_followup(monkeypatch):
    inference_calls = []

    async def kernel_controlled_inference(*args, **kwargs):
        inference_calls.append((args, kwargs))
        return "[]"

    capability = ResearchCapability(
        _Store(),
        source_policy=SourcePolicy(allowed_domains=("example.test",)),
        discovery_providers=(_DiscoveryProvider(["https://example.test/a"]),),
    )

    async def fake_fetch(request, args, context):
        return SimpleNamespace(
            status=1,
            output=json.dumps({"source": {"id": "source-a", "canonical_uri": args["uri"]}}),
            metadata={"bytes": 10},
            error=None,
        )

    capability.service._fetch = fake_fetch
    capability.service._utility_inference = _InferenceSentinel()

    result = await capability.invoke(
        CapabilityRequest(
            capability_id="research",
            task_id="task-research-authority",
            call_id="call-research-authority",
            arguments={
                "operation": "run",
                "objective": "find evidence",
                "queries": ["first query", "second query"],
                "autonomous": True,
                "max_research_rounds": 3,
                "max_sources": 3,
            },
        )
    )

    assert result.status is CapabilityResultStatus.OK
    assert inference_calls == []
    payload = json.loads(result.output)
    assert payload["autonomous_acquisition"]["rounds"] == 3
    assert payload["autonomous_acquisition"]["suggested_followup_needed"] is True
