"""Admission-level speculative coding authority."""

from __future__ import annotations

import pytest

from athena.protocol.tasks import AgentRequest, AutonomyLevel, MutationMode
from athena.service.service import AthenaService
from athena.service.work_classification import (
    SpeculationDepth,
    WorkClass,
)


async def _spec(prompt: str):
    service = AthenaService.in_memory()
    await service.start()
    return await service._build_task_spec(
        AgentRequest(prompt=prompt),
        "session-classification",
    )


@pytest.mark.asyncio
async def test_complex_coding_prompt_defaults_to_speculative_at_admission():
    for prompt in (
        "fix the parser across the repo and run tests",
        "refactor the authentication subsystem and update all callers",
        "migrate the module boundary and verify the suite",
    ):
        spec = await _spec(prompt)
        assert spec.workspace is not None
        assert spec.workspace.mutation_mode is MutationMode.SPECULATIVE, prompt
        assert spec.metadata["autonomy"] == AutonomyLevel.SUPERVISED.value
        assert spec.metadata["_athena_work_class"] == WorkClass.COMPLEX_CODING.value
        assert spec.metadata["_athena_speculation_depth"] == SpeculationDepth.SINGLE_CANDIDATE.value


@pytest.mark.asyncio
async def test_explicit_direct_mode_stays_the_operator_escape_hatch():
    prompt = "fix the parser across the repo and run tests"
    request = AgentRequest(
        prompt=prompt,
        mutation_mode=MutationMode.DIRECT,
        metadata={},
    )
    service = AthenaService.in_memory()
    await service.start()
    spec = await service._build_task_spec(request, "session-classification-direct")
    assert spec.workspace is not None
    assert spec.workspace.mutation_mode is MutationMode.DIRECT, prompt


@pytest.mark.asyncio
async def test_simple_and_noncoding_work_do_not_claim_complex_speculation():
    service = AthenaService.in_memory()
    await service.start()
    for prompt, expected_class in (
        ("fix a typo in the README", WorkClass.SIMPLE_EDIT),
        ("tell me a joke", WorkClass.NON_CODING),
    ):
        spec = await service._build_task_spec(AgentRequest(prompt=prompt), "session-simple")
        assert spec.metadata.get("_athena_work_class") != WorkClass.COMPLEX_CODING.value, prompt


@pytest.mark.asyncio
async def test_ambiguous_mutating_coding_defaults_to_complex():
    service = AthenaService.in_memory()
    await service.start()
    spec = await service._build_task_spec(
        AgentRequest(prompt="update the auth subsystem and tests"),
        "session-ambiguous",
    )
    assert spec.metadata.get("_athena_work_class") == WorkClass.COMPLEX_CODING.value
