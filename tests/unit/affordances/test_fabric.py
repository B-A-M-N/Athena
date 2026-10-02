from __future__ import annotations

import asyncio
from dataclasses import replace

import pytest

from athena.affordances import (
    AffordanceScope,
    DependencyRequirement,
    CapabilityFabric,
    GeneratedCapability,
    GeneratedCapabilityStore,
)
from athena.capabilities.registry import CapabilityRegistry
from athena.protocol.capabilities import (
    CapabilityDescriptor,
    CapabilityOrigin,
    CapabilityResult,
    CapabilityResultStatus,
)
from athena.protocol.tasks import WorkspaceSpec
from athena.state.database import Database
from athena.synthesis.engine import SynthesisEngine


class _Executor:
    def __init__(self, capability_id: str) -> None:
        self.descriptor = CapabilityDescriptor(
            id=capability_id,
            description=capability_id,
            input_schema={"type": "object"},
            tags=frozenset(
                [
                    capability_id,
                    *{
                        "fs": "file read inspect fix",
                        "execute": "run test tests command",
                        "git": "diff repository",
                        "research": "source latest release evidence",
                        "diagnostics": "inspect broken debug",
                    }.get(capability_id, "").split(),
                ]
            ),
            origin=CapabilityOrigin.PROJECT,
        )

    async def invoke(self, request, **kwargs):
        return CapabilityResult(
            request.call_id,
            request.capability_id,
            CapabilityResultStatus.OK,
        )


class _CandidateProofStore:
    def __init__(self, candidate):
        self.candidate = candidate
        self.updated = None

    async def get(self, capability_id, *, task_id=None, **kwargs):
        del kwargs
        if capability_id == self.candidate.id and task_id == self.candidate.task_scope:
            return self.candidate
        return None

    async def update_proof(self, capability_id, proof_record):
        assert capability_id == self.candidate.id
        self.updated = proof_record
        return self.candidate


class _ToggleStore:
    def __init__(self) -> None:
        self.fail = False
        self.saved: list[GeneratedCapability] = []

    async def save(self, capability, *, owner):
        del owner
        if self.fail:
            raise OSError("durable store unavailable")
        self.saved.append(capability)


def _generated(
    scope: AffordanceScope,
    *,
    project: str | None = None,
    user: str | None = None,
    capability_id: str = "generated.echo",
):
    return GeneratedCapability(
        id=capability_id,
        name="echo",
        description="echo",
        implementation="def run(args):\n    return args\n",
        input_schema={"type": "object"},
        scope=scope,
        project_scope=project,
        task_scope="task-1" if scope is AffordanceScope.TASK else None,
        effective_authority=frozenset({"READ_LOCAL"}),
        user_scope=user,
        validation_state="PROMOTED",
        proof_record={"all_passed": True},
    )


def test_overlay_precedence_and_task_cleanup():
    registry = CapabilityRegistry()
    registry.register(_Executor("shared"))
    fabric = CapabilityFabric(registry)
    user = _Executor("shared")
    project = _Executor("shared")
    task = _Executor("shared")

    fabric.register_user("athena", user)
    fabric.register_project("repo", project)
    fabric.register_task("task-1", task)

    assert fabric.executor_for("shared", user_id="athena").__class__ is user.__class__
    assert (
        fabric.executor_for("shared", project_id="repo", user_id="athena").__class__
        is project.__class__
    )
    assert (
        fabric.executor_for(
            "shared", task_id="task-1", project_id="repo", user_id="athena"
        ).__class__
        is task.__class__
    )

    fabric.unregister_task("task-1")
    assert (
        fabric.executor_for(
            "shared", task_id="task-1", project_id="repo", user_id="athena"
        ).__class__
        is project.__class__
    )


def test_search_uses_current_generated_prerequisite_evidence(tmp_path):
    registry = CapabilityRegistry()
    registry.register(_Executor("native.parser"))
    fabric = CapabilityFabric(registry)
    generated = GeneratedCapability(
        id="generated.parser",
        name="parser",
        description="Parse project output",
        implementation="def run(args):\n    return args\n",
        input_schema={"type": "object"},
        scope=AffordanceScope.PROJECT,
        project_scope="repo",
        validation_state="PROMOTED",
        lifecycle_state="PROMOTED",
        required_capabilities=("native.parser", "missing.parser"),
    )
    fabric.register_project("repo", _Executor(generated.id), generated=generated)

    result = fabric.search(
        "parser",
        project_id="repo",
        user_id="athena",
        workspace=WorkspaceSpec(id="repo", root=str(tmp_path)),
    )

    item = next(item for item in result if item["id"] == generated.id)
    assert item["optimizer"]["dependency_available"] is False
    assert item["optimizer"]["environment_compatible"] is False


def test_real_fabric_search_keeps_casual_prose_out_of_action_surface():
    registry = CapabilityRegistry()
    for capability_id in ("fs", "execute", "git", "research", "diagnostics"):
        registry.register(_Executor(capability_id))
    fabric = CapabilityFabric(registry)

    cases = {
        "hello": set(),
        "thanks": set(),
        "tell me a short joke": set(),
        "explain recursion": set(),
        "what is 2 + 2": set(),
        "read pyproject.toml": {"fs"},
        "show me the git diff": {"git"},
        "run the tests": {"execute"},
        "fix the failing tests": {"fs", "execute"},
        "inspect why this app is broken": {"fs", "diagnostics"},
        "research the latest release": {"research"},
    }

    for query, expected in cases.items():
        actual = {item["id"] for item in fabric.search(query)}
        assert actual == expected, query


def test_search_rejects_missing_locked_generated_dependency(tmp_path):
    generated = GeneratedCapability(
        id="generated.package",
        name="package parser",
        description="Parse with a locked package",
        implementation="def run(args):\n    return args\n",
        input_schema={"type": "object"},
        scope=AffordanceScope.PROJECT,
        project_scope="repo",
        validation_state="PROMOTED",
        lifecycle_state="PROMOTED",
        required_dependencies=(DependencyRequirement(name="demo-package"),),
        dependency_lock={"environment_fingerprint": "expected"},
    )
    fabric = CapabilityFabric(CapabilityRegistry())
    fabric.register_project("repo", _Executor(generated.id), generated=generated)

    item = fabric.search(
        "package",
        project_id="repo",
        user_id="athena",
        workspace=WorkspaceSpec(id="repo", root=str(tmp_path)),
    )[0]
    assert item["optimizer"]["dependency_available"] is False
    assert item["optimizer"]["environment_compatible"] is False


def test_search_ranks_generated_tools_by_verified_reuse_and_verification():
    fabric = CapabilityFabric(CapabilityRegistry())
    common = {
        "name": "parser",
        "description": "Parse project output",
        "input_schema": {"type": "object"},
        "scope": AffordanceScope.PROJECT,
        "project_scope": "repo",
        "validation_state": "PROMOTED",
        "lifecycle_state": "PROMOTED",
        "quality_score": 0.0,
    }
    unproven = GeneratedCapability(
        id="generated.parser.unproven",
        implementation="def run(args):\n    return {'value': 1}\n",
        **common,
    )
    proven = GeneratedCapability(
        id="generated.parser.proven",
        implementation="def run(args):\n    return {'value': 2}\n",
        proof_record={
            "metric_provenance": {
                "reuse_count": "canonical_generated_invocation",
                "downstream_verifications": "canonical_passing_verification",
            },
            "reuse_count": 4,
            "downstream_verifications": 2,
        },
        use_count=4,
        success_count=4,
        **common,
    )
    fabric.register_project("repo", _Executor(unproven.id), generated=unproven)
    fabric.register_project("repo", _Executor(proven.id), generated=proven)

    result = fabric.search(
        "parser",
        project_id="repo",
        user_id="athena",
        workspace=WorkspaceSpec(id="repo", root="/tmp"),
    )
    assert [item["id"] for item in result[:2]] == [
        proven.id,
        unproven.id,
    ]
    assert result[0]["optimizer"]["downstream_verifications"] == 2


@pytest.mark.asyncio
async def test_candidate_receives_event_derived_proof_after_retention():
    candidate = _generated(
        AffordanceScope.CANDIDATE,
        capability_id="generated.candidate-proof",
    )
    candidate = replace(candidate, task_scope="task-1")
    store = _CandidateProofStore(candidate)
    fabric = CapabilityFabric(CapabilityRegistry(), store=store)
    task_record = GeneratedCapability(
        id=candidate.id,
        name=candidate.name,
        description=candidate.description,
        implementation=candidate.implementation,
        input_schema=candidate.input_schema,
        scope=AffordanceScope.TASK,
        task_scope="task-1",
        validation_state="VALIDATED",
    )
    fabric.register_task("task-1", _Executor(task_record.id), generated=task_record)

    await fabric.update_generated_proof(
        task_record.id,
        {"downstream_verifications": 1, "usage": {"uses": 3}},
    )
    assert store.updated["downstream_verifications"] == 1


async def test_generated_store_round_trips_and_checks_hashes(tmp_path):
    path = str(tmp_path / "fabric.db")
    db = Database(path)
    store = GeneratedCapabilityStore(db)
    capability = _generated(AffordanceScope.PROJECT, project="repo")
    await store.save(capability, owner="repo")
    loaded = await store.get(capability.id, project_id="repo")
    assert loaded is not None
    assert loaded.implementation == capability.implementation
    assert loaded.code_hash == capability.code_hash
    assert (await store.list(project_id="repo"))[0].id == capability.id
    await db.close()

    db = Database(path)
    loaded = await GeneratedCapabilityStore(db).get(capability.id, project_id="repo")
    assert loaded is not None
    assert await GeneratedCapabilityStore(db).get(capability.id, project_id="other") is None
    await db.close()


async def test_generated_store_scopes_user_records(tmp_path):
    db = Database(str(tmp_path / "scopes.db"))
    store = GeneratedCapabilityStore(db)
    await store.save(
        _generated(AffordanceScope.USER, user="alice", capability_id="gen.alice"),
        owner="alice",
    )
    await store.save(
        _generated(AffordanceScope.USER, user="bob", capability_id="gen.bob"),
        owner="bob",
    )

    assert [c.id for c in await store.list(user_id="alice")] == ["gen.alice"]
    assert [c.id for c in await store.list(user_id="bob")] == ["gen.bob"]
    assert await store.list(user_id="mallory") == []
    await db.close()


async def test_generated_candidate_lifecycle_is_durable_and_gc_explicit(tmp_path):
    db = Database(str(tmp_path / "candidate.db"))
    store = GeneratedCapabilityStore(db)
    candidate = GeneratedCapability(
        id="gen.candidate",
        name="candidate",
        description="candidate lifecycle",
        implementation="def run(args):\n    return args\n",
        input_schema={"type": "object"},
        scope=AffordanceScope.CANDIDATE,
        task_scope="task-1",
        lifecycle_state="CANDIDATE",
        proof_record={"all_passed": True},
        quality_score=0.8,
        dependency_lock={"fingerprint": "env-1"},
    )
    await store.save(candidate, owner="task-1")
    await store.save(
        GeneratedCapability.from_record(
            {
                **candidate.to_record(),
                "use_count": 2,
                "success_count": 2,
                "proof_record": {"all_passed": True, "usage": {"uses": 2}},
            }
        ),
        owner="task-1",
    )
    loaded = await store.get(candidate.id, task_id="task-1")
    assert loaded is not None
    assert loaded.lifecycle_state == "CANDIDATE"
    assert loaded.dependency_lock["fingerprint"] == "env-1"
    assert await store.history(candidate.id, owner="task-1")

    await store.transition(candidate.id, "PROMOTED", owner="task-1", reason="reviewed")
    promoted = await store.get(candidate.id, task_id="task-1")
    assert promoted is not None and promoted.lifecycle_state == "PROMOTED"
    assert any(
        event.get("to") == "PROMOTED" for event in await store.history(candidate.id, owner="task-1")
    )

    assert await store.disable(candidate.id, owner="task-1") is True
    assert await store.get(candidate.id, task_id="task-1") is None
    history = await store.history(candidate.id, owner="task-1")
    assert any(event.get("to") == "DEPRECATED" for event in history)
    assert await store.garbage_collect() == 1
    assert await store.history(candidate.id, owner="task-1") == []
    await db.close()


@pytest.mark.asyncio
async def test_failed_durable_revision_activation_keeps_predecessor_live():
    store = _ToggleStore()
    fabric = CapabilityFabric(CapabilityRegistry(), store=store)
    predecessor = _generated(
        AffordanceScope.PROJECT,
        project="repo",
        capability_id="gen.revision-v1",
    )
    predecessor_executor = _Executor(predecessor.id)
    fabric.register_project("repo", predecessor_executor, generated=predecessor)
    await fabric.flush()

    successor = replace(
        predecessor,
        id="gen.revision-v2",
        implementation="def run(args):\n    return {'revision': 2, 'args': args}\n",
        code_hash="",
        revision=2,
        parent_revision=1,
        active_revision=2,
        supersedes=(predecessor.id,),
    )
    successor_executor = _Executor(successor.id)
    store.fail = True
    fabric.register_project("repo", successor_executor, generated=successor)
    with pytest.raises(RuntimeError, match="generated capability persistence failed"):
        await fabric.flush()

    assert fabric.executor_for(predecessor.id, project_id="repo") is predecessor_executor
    assert not fabric.has(successor.id, project_id="repo")


@pytest.mark.asyncio
async def test_concurrent_successors_have_one_active_family_winner(tmp_path):
    path = str(tmp_path / "revision-race.db")
    seed_db = Database(path)
    seed_store = GeneratedCapabilityStore(seed_db)
    predecessor = _generated(
        AffordanceScope.PROJECT,
        project="repo",
        capability_id="gen.race-v1",
    )
    await seed_store.save(predecessor, owner="repo")

    first_db = Database(path)
    second_db = Database(path)
    first_store = GeneratedCapabilityStore(first_db)
    second_store = GeneratedCapabilityStore(second_db)
    first = replace(
        predecessor,
        id="gen.race-v2a",
        revision=2,
        parent_revision=1,
        active_revision=2,
        supersedes=(predecessor.id,),
    )
    second = replace(first, id="gen.race-v2b")
    results = await asyncio.gather(
        first_store.save(first, owner="repo"),
        second_store.save(second, owner="repo"),
        return_exceptions=True,
    )

    failures = [result for result in results if isinstance(result, BaseException)]
    assert len(failures) == 1
    assert "stale generated capability successor" in str(failures[0])
    active = await first_db.fetch_one(
        "SELECT capability_id, revision FROM generated_active_families "
        "WHERE scope = ? AND owner = ? AND family_id = ?",
        ("project", "repo", predecessor.family_id),
    )
    assert active is not None
    assert active["capability_id"] in {first.id, second.id}
    assert active["revision"] == 2

    await seed_db.close()
    await first_db.close()
    await second_db.close()


async def test_candidate_can_be_explicitly_promoted_without_cross_scope_collision(tmp_path):
    db = Database(str(tmp_path / "candidate-promotion.db"))
    store = GeneratedCapabilityStore(db)
    candidate = GeneratedCapability(
        id="gen.promote",
        name="promote",
        description="candidate promotion",
        implementation="def run(args):\n    return args\n",
        input_schema={"type": "object"},
        scope=AffordanceScope.CANDIDATE,
        task_scope="task-1",
        provenance={"task_id": "task-1"},
        lifecycle_state="CANDIDATE",
        validation_state="VALIDATED",
        proof_record={"all_passed": True},
    )
    await store.save(candidate, owner="task-1")

    promoted = GeneratedCapability.from_record(
        {
            **candidate.to_record(),
            "scope": AffordanceScope.PROJECT.value,
            "task_scope": None,
            "project_scope": "repo",
            "lifecycle_state": "PROMOTED",
            "validation_state": "PROMOTED",
            "provenance": {"task_id": "task-1", "promoted_from": "task"},
        }
    )
    await store.save(promoted, owner="repo")

    loaded = await store.get(promoted.id, project_id="repo")
    assert loaded is not None
    assert loaded.scope is AffordanceScope.PROJECT
    assert loaded.lifecycle_state == "PROMOTED"
    assert any(
        event.get("to") == "PROMOTED" for event in await store.history(promoted.id, owner="repo")
    )
    await db.close()


async def test_fabric_rehydrates_only_visible_promoted_records(tmp_path):
    db = Database(str(tmp_path / "rehydrate.db"))
    store = GeneratedCapabilityStore(db)
    await store.save(
        _generated(AffordanceScope.PROJECT, project="repo", capability_id="gen.repo"),
        owner="repo",
    )
    await store.save(
        _generated(AffordanceScope.PROJECT, project="other", capability_id="gen.other"),
        owner="other",
    )
    fabric = CapabilityFabric(CapabilityRegistry(), store=store)
    loaded = await fabric.load_persisted(
        lambda generated: _Executor(generated.id),
        project_id="repo",
        user_id="athena",
    )

    assert loaded == ["gen.repo"]
    assert fabric.has("gen.repo", project_id="repo")
    assert not fabric.has("gen.other", project_id="repo")
    await db.close()


@pytest.mark.athena_scenario("AUTH-002")
def test_restore_executor_rechecks_source_and_output_contract():
    generated = GeneratedCapability(
        id="gen.restore",
        name="restore",
        description="rehydration contract",
        implementation='def run(args):\n    return {"ok": True}\n',
        input_schema={"type": "object"},
        output_schema={
            "type": "object",
            "required": ["ok"],
            "properties": {"ok": {"type": "boolean"}},
            "additionalProperties": False,
        },
        scope=AffordanceScope.PROJECT,
        project_scope="repo",
        validation_state="PROMOTED",
        proof_record={"all_passed": True},
    )

    executor = SynthesisEngine().restore_executor(generated)
    assert executor.descriptor.output_schema == generated.output_schema


@pytest.mark.athena_scenario("AUTH-002")
def test_restore_executor_rejects_persisted_source_escape():
    generated = GeneratedCapability(
        id="gen.invalid",
        name="invalid",
        description="invalid rehydration",
        implementation=("import subprocess\ndef run(args):\n    return subprocess.run(args)\n"),
        input_schema={"type": "object"},
        scope=AffordanceScope.PROJECT,
        project_scope="repo",
        validation_state="PROMOTED",
        proof_record={"all_passed": True},
    )

    with pytest.raises(ValueError, match="source checks"):
        SynthesisEngine().restore_executor(generated)


@pytest.mark.athena_scenario("AUTH-002")
def test_restore_executor_rejects_persisted_authority_outside_profile():
    generated = GeneratedCapability(
        id="gen.authority",
        name="authority",
        description="invalid authority metadata",
        implementation='def run(args):\n    return {"ok": True}\n',
        input_schema={"type": "object"},
        scope=AffordanceScope.PROJECT,
        project_scope="repo",
        effective_authority=frozenset({"PRIVILEGED"}),
        validation_state="PROMOTED",
        proof_record={"all_passed": True},
    )

    with pytest.raises(ValueError, match="sandbox profile"):
        SynthesisEngine().restore_executor(generated)


@pytest.mark.asyncio
async def test_generated_canary_can_be_reverted_to_exact_predecessor():
    fabric = CapabilityFabric(CapabilityRegistry())
    predecessor = replace(
        _generated(
            AffordanceScope.PROJECT,
            project="repo",
            capability_id="generated.family.v1",
        ),
        family_id="generated.family",
        revision=1,
    )
    predecessor_executor = _Executor(predecessor.id)
    fabric.register_project("repo", predecessor_executor, generated=predecessor)
    successor = replace(
        predecessor,
        id="generated.family.v2",
        implementation="def run(args):\n    return {'version': 2}\n",
        code_hash="",
        revision=2,
        parent_revision=1,
        active_revision=2,
        supersedes=(predecessor.id,),
        superseded_by=None,
        lifecycle_state="CANARY",
    )

    await fabric.activate_canary(successor, _Executor(successor.id), owner="repo")
    assert fabric.has(successor.id, project_id="repo")
    assert not fabric.has(predecessor.id, project_id="repo")

    reverted = await fabric.revert_canary(
        successor.id,
        predecessor_executor,
        owner="repo",
    )
    assert reverted == predecessor.id
    assert fabric.has(predecessor.id, project_id="repo")
    assert not fabric.has(successor.id, project_id="repo")


@pytest.mark.asyncio
async def test_durable_canary_activation_and_rollback_survive_restart(tmp_path):
    from athena.affordances.store import GeneratedCapabilityStore
    from athena.state.database import Database

    db_path = str(tmp_path / "generated.db")
    db = Database(db_path)
    await db._ensure_ready()
    try:
        store = GeneratedCapabilityStore(db)
        fabric = CapabilityFabric(CapabilityRegistry(), store=store)
        predecessor = replace(
            _generated(
                AffordanceScope.PROJECT, project="repo", capability_id="generated.durable.v1"
            ),
            family_id="generated.durable",
            revision=1,
            lifecycle_state="PROMOTED",
        )
        predecessor_executor = _Executor(predecessor.id)
        await store.save(predecessor, owner="repo")
        fabric.install_persisted_executor(predecessor, predecessor_executor)
        successor = replace(
            predecessor,
            id="generated.durable.v2",
            implementation="def run(args):\n    return {'version': 2}\n",
            code_hash="",
            revision=2,
            parent_revision=1,
            active_revision=2,
            supersedes=(predecessor.id,),
            superseded_by=None,
            lifecycle_state="CANARY",
        )
        await fabric.activate_canary(successor, _Executor(successor.id), owner="repo")
        assert fabric.has(successor.id, project_id="repo")
        assert not fabric.has(predecessor.id, project_id="repo")

        # A new fabric over the same durable store sees the canary as active.
        restarted = CapabilityFabric(
            CapabilityRegistry(), store=GeneratedCapabilityStore(Database(db_path))
        )
        await restarted.load_persisted(
            lambda record: _Executor(record.id),
            project_id="repo",
        )
        assert restarted.has(successor.id, project_id="repo")
        assert not restarted.has(predecessor.id, project_id="repo")

        reverted = await fabric.revert_canary(
            successor.id,
            predecessor_executor,
            owner="repo",
        )
        assert reverted == predecessor.id
        assert fabric.has(predecessor.id, project_id="repo")
        assert not fabric.has(successor.id, project_id="repo")
        assert (await store.get(predecessor.id, project_id="repo")).lifecycle_state == "PROMOTED"
    finally:
        await db.close()
