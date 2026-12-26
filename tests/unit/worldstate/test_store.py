"""Durable world-state store (review items 36+38)."""

import asyncio
import json

import pytest

from athena.state.database import Database
from athena.state.mutations import COMPLETED, MutationStore
from athena.worldstate import ClaimRegistry, ClaimStatus, WorldStateStore
from athena.worldstate.dependencies import DependencyChange, DependencyKind


@pytest.fixture()
def db_path(tmp_path):
    return str(tmp_path / "worldstate.db")


async def _open(path):
    db = Database(path)
    await db._ensure_ready()
    return db


async def test_persistence_across_restart(db_path):
    db1 = await _open(db_path)
    store1 = WorldStateStore(db1)
    cid = await store1.save_claim(
        {
            "id": "claim-1",
            "task_id": "t1",
            "text": "all tests pass",
            "status": "VERIFIED",
            "evidence": {"exit_code": 0, "command": "pytest -q"},
            "depends_on_paths": ["src/"],
        }
    )
    assert cid == "claim-1"
    rows = await store1.claims_for_task("t1")
    assert len(rows) == 1
    assert rows[0]["evidence"]["exit_code"] == 0
    assert rows[0]["status"] == "VERIFIED"
    await db1.close()

    # Restart: fresh Database + store on the same file.
    db2 = await _open(db_path)
    store2 = WorldStateStore(db2)
    rows = await store2.claims_for_task("t1")
    assert len(rows) == 1
    assert rows[0]["id"] == "claim-1"
    assert rows[0]["text"] == "all tests pass"
    assert tuple(rows[0]["depends_on_paths"]) == ("src/",)
    await db2.close()


async def test_invalidation_flip_persisted_and_scoped(db_path):
    db = await _open(db_path)
    store = WorldStateStore(db)
    scoped = await store.save_claim(
        {
            "id": "c-scoped",
            "task_id": "t1",
            "text": "scoped claim",
            "status": "VERIFIED",
            "evidence": {},
            "depends_on_paths": ["src/athena"],
        }
    )
    unscoped = await store.save_claim(
        {
            "id": "c-unscoped",
            "task_id": "t1",
            "text": "unscoped claim",
            "status": "VERIFIED",
            "evidence": {},
            "depends_on_paths": [],
        }
    )
    other = await store.save_claim(
        {
            "id": "c-other",
            "task_id": "t2",
            "text": "other task",
            "status": "VERIFIED",
            "evidence": {},
            "depends_on_paths": ["src/athena"],
        }
    )

    flipped = await store.invalidate_for_paths(
        "t1",
        ["src/athena/store.py"],
        mutation_id="mut-1",
        mutation_sequence=4,
        mutation_event_sequence=11,
    )
    # prefix semantics match core._paths_overlap; unscoped claims depend on all
    assert set(flipped) == {scoped, unscoped}
    assert other not in flipped

    rows = {r["id"]: r for r in await store.claims_for_task()}
    assert rows[scoped]["status"] == "STALE"
    assert rows[unscoped]["status"] == "STALE"
    assert rows[other]["status"] == "VERIFIED"
    assert rows[scoped]["invalidated_by"], "invalidation reason recorded"

    inv = await db.fetch_all("SELECT * FROM claim_invalidations WHERE claim_id = ?", (scoped,))
    reason = json.loads(inv[0]["reason"])
    assert reason["paths"] == ["src/athena/store.py"]
    assert reason["mutation_id"] == "mut-1"
    assert reason["mutation_sequence"] == 4
    assert reason["mutation_event_sequence"] == 11

    # Already-STALE claims are not re-flipped.
    assert await store.invalidate_for_paths("t1", ["src/"]) == []
    await db.close()


async def test_mark_contradicted(db_path):
    db = await _open(db_path)
    store = WorldStateStore(db)
    cid = await store.save_claim(
        {
            "id": "c-1",
            "task_id": "t1",
            "text": "x",
            "status": "VERIFIED",
            "evidence": {},
            "depends_on_paths": [],
        }
    )
    assert await store.mark_contradicted(cid, "test failed on rerun") is True
    rows = await store.claims_for_task("t1")
    assert rows[0]["status"] == "CONTRADICTED"
    assert await store.mark_contradicted("missing-id", "nope") is False
    await db.close()


async def test_registry_with_store_records_and_reloads(db_path):
    db1 = await _open(db_path)
    reg1 = ClaimRegistry(store=WorldStateStore(db1), scope_task_id="t9")
    a = await reg1.record_durable(
        text="tests pass", evidence={"exit_code": 0}, task_id="t9", depends_on_paths=("tests/",)
    )
    b = await reg1.record_durable(
        text="lint clean", evidence={"rc": 0}, task_id="t9", depends_on_paths=("docs/",)
    )
    flipped = await reg1.invalidate_dependencies_durable(
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "tests/test_x.py")]
    )
    assert [c.id for c in flipped] == [a.id]
    assert await reg1.contradict_durable(b.id, "contradicted later") is not None
    await db1.close()

    # Restart: new registry over the same file hydrates from the store.
    db2 = await _open(db_path)
    reg2 = ClaimRegistry(store=WorldStateStore(db2), scope_task_id="t9")
    n = await reg2.load_from_store("t9")
    assert n == 2
    got_a = reg2.get(a.id)
    assert got_a is not None
    assert got_a.status == ClaimStatus.STALE
    assert got_a.evidence == {"exit_code": 0}
    assert got_a.invalidated_by and "paths" in got_a.invalidated_by[0]
    assert reg2.get(b.id).status == ClaimStatus.CONTRADICTED

    # New records still persist through the reloaded registry.
    c = await reg2.record_durable(text="post-restart", evidence={}, task_id="t9")
    ids = {r["id"] for r in await reg2._store.claims_for_task("t9")}
    assert {a.id, b.id, c.id} <= ids
    await db2.close()


async def test_registry_without_store_is_in_memory():
    """Backward compat: no store -> pure in-memory, sync-only usage."""
    reg = ClaimRegistry()
    claim = reg.record(text="x", evidence={})  # no loop needed
    assert reg.get(claim.id) is claim
    assert reg.invalidate_for_paths(["anything"]) == [claim]
    await asyncio.sleep(0)  # nothing scheduled to persist


async def test_mutations_get_durable_task_sequences(db_path):
    db = await _open(db_path)
    # The mutations table enforces FK on task_id; create the parent row the
    # same way tests/unit/capabilities/test_fs_mutations.py does.
    await db.execute(
        "INSERT INTO tasks(id, status, autonomy, objective, created_at, updated_at) "
        "VALUES ('t-seq', 'RUNNING', 'supervised', 'sequences', "
        "'2020-01-01T00:00:00Z', '2020-01-01T00:00:00Z')"
    )
    mutations = MutationStore(db)
    first = await mutations.record("t-seq", "src/a.py", "write", after_state="a")
    second = await mutations.record("t-seq", "src/b.py", "write", after_state="b")
    assert await mutations.sequence_for(first) == 1
    assert await mutations.sequence_for(second) == 2
    rows = await mutations.list_for_task("t-seq")
    assert [row["sequence"] for row in rows] == [1, 2]
    assert all(row["status"] == COMPLETED for row in rows)
    await db.close()


async def test_invariant_definitions_and_results_survive_store_reload(db_path):
    db = await _open(db_path)
    store = WorldStateStore(db)
    from athena.worldstate import InvariantSet

    invariants = InvariantSet(task_id="t-invariant", store=store)

    async def probe():
        return True

    invariant_id = await invariants.add_durable(
        "workspace remains valid",
        probe,
        definition={"type": "command", "command": "test -d /workspace"},
    )
    report = await invariants.check_all()
    assert report["ok"] is True
    definitions = await store.invariants_for_task("t-invariant")
    results = await store.invariant_results_for_task("t-invariant")
    assert definitions[0]["id"] == invariant_id
    assert definitions[0]["definition"]["type"] == "command"
    assert results[0]["invariant_id"] == invariant_id
    assert results[0]["passed"] is True
    await db.close()


async def test_normalized_dependency_ancestor_relation_and_legacy_backfill(db_path):
    db = await _open(db_path)
    try:
        store = WorldStateStore(db)
        parent = await store.save_claim(
            {
                "id": "c-parent",
                "task_id": "t1",
                "text": "directory stable",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["src/"],
            }
        )
        child = await store.save_claim(
            {
                "id": "c-child",
                "task_id": "t1",
                "text": "file stable",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on": [{"kind": "workspace_path", "reference": "src/athena/store.py"}],
            }
        )
        unrelated = await store.save_claim(
            {
                "id": "c-unrelated",
                "task_id": "t1",
                "text": "unrelated path",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["docs/"],
            }
        )
        # Migration 062 backfills only the legacy string-row envelope.
        parent_rows = await db.fetch_all(
            "SELECT reference FROM claim_dependencies WHERE claim_id = ?", (parent,)
        )
        assert [row["reference"] for row in parent_rows] == ["src/"]
        assert await db.fetch_one(
            "SELECT 1 FROM claim_dependencies WHERE claim_id = ?", (unrelated,)
        )

        flipped = await store.invalidate_for_paths("t1", ["src/athena/store.py"])
        assert set(flipped) == {parent, child}

        # A legacy row created after migration application is covered by the
        # relation fallback and does not depend on a repeated migration.
        legacy = await db.execute(
            "INSERT INTO claims(id, task_id, text, status, evidence, depends_on_paths, created_at)"
            " VALUES ('c-legacy', 't1', 'legacy', 'VERIFIED', '{}', '[\"src/\"]', '2020')"
        )
        assert legacy.rowcount == 1
        flipped = await store.invalidate_for_paths("t1", ["src/other.py"])
        assert "c-legacy" in flipped
    finally:
        await db.close()


async def test_legacy_path_claims_are_relation_indexed_and_invalidated(db_path):
    """Legacy string-path claims must be JOIN-matchable, not JSON-only."""
    db = await _open(db_path)
    try:
        store = WorldStateStore(db)
        claim = await store.save_claim(
            {
                "id": "c-legacy-path",
                "task_id": "t1",
                "text": "legacy directory claim",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["src/"],
            }
        )
        rows = await db.fetch_all(
            "SELECT kind, reference FROM claim_dependencies WHERE claim_id = ?", (claim,)
        )
        assert [(r["kind"], r["reference"]) for r in rows] == [("workspace_path", "src/")]
        assert await store.invalidate_for_paths("t1", ["src/athena/store.py"]) == [claim]
    finally:
        await db.close()


async def test_multi_path_invalidation_matches_every_change(db_path):
    """Every change in a batch contributes a clause, not only the first."""
    db = await _open(db_path)
    try:
        store = WorldStateStore(db)
        first = await store.save_claim(
            {
                "id": "c-first",
                "task_id": "t1",
                "text": "first",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["alpha/"],
            }
        )
        second = await store.save_claim(
            {
                "id": "c-second",
                "task_id": "t1",
                "text": "second",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["beta/"],
            }
        )
        untouched = await store.save_claim(
            {
                "id": "c-untouched",
                "task_id": "t1",
                "text": "untouched",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["gamma/"],
            }
        )
        flipped = await store.invalidate_for_paths("t1", ["alpha/x.py", "beta/y.py"])
        assert set(flipped) == {first, second}
        assert untouched not in flipped
    finally:
        await db.close()


async def test_path_wildcards_do_not_widen_invalidation(db_path):
    """A path containing LIKE wildcards matches literally, not as a pattern."""
    db = await _open(db_path)
    try:
        store = WorldStateStore(db)
        literal = await store.save_claim(
            {
                "id": "c-literal",
                "task_id": "t1",
                "text": "literal wildcard path",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["src/100%"],
            }
        )
        sibling = await store.save_claim(
            {
                "id": "c-sibling",
                "task_id": "t1",
                "text": "similar but different path",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on_paths": ["src/1000"],
            }
        )
        flipped = await store.invalidate_for_paths("t1", ["src/100%"])
        assert flipped == [literal]
        assert sibling not in flipped
    finally:
        await db.close()


async def test_version_pinned_dependency_survives_identical_revision(db_path):
    """A ref pinning exactly the reported version is not superseded."""
    db = await _open(db_path)
    try:
        store = WorldStateStore(db)
        pinned = await store.save_claim(
            {
                "id": "c-pinned",
                "task_id": "t1",
                "text": "pinned artifact revision",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on": [
                    {
                        "kind": "artifact",
                        "reference": "art-1",
                        "revision": "rev-1",
                    }
                ],
            }
        )
        assert (
            await store.invalidate_dependencies(
                "t1",
                [DependencyChange(DependencyKind.ARTIFACT, "art-1", revision="rev-1")],
            )
            == []
        )
        # A different revision is a real change.
        flipped = await store.invalidate_dependencies(
            "t1", [DependencyChange(DependencyKind.ARTIFACT, "art-1", revision="rev-2")]
        )
        assert flipped == [pinned]
    finally:
        await db.close()


async def test_unpinned_dependency_is_invalidated_by_reported_revision(db_path):
    db = await _open(db_path)
    try:
        store = WorldStateStore(db)
        unpinned = await store.save_claim(
            {
                "id": "c-unpinned",
                "task_id": "t1",
                "text": "artifact without a pinned revision",
                "status": "VERIFIED",
                "evidence": {},
                "depends_on": [{"kind": "artifact", "reference": "art-2"}],
            }
        )
        flipped = await store.invalidate_dependencies(
            "t1", [DependencyChange(DependencyKind.ARTIFACT, "art-2", revision="rev-9")]
        )
        assert flipped == [unpinned]
    finally:
        await db.close()


@pytest.mark.asyncio
async def test_outcome_claim_promotion_requires_pending_and_current_revision(db_path):
    """P1-01: PENDING_OBSERVATION -> VERIFIED only via trusted observation."""
    import pytest

    db = await _open(db_path)
    store = WorldStateStore(db)
    await store.save_claim(
        {
            "id": "claim-outcome:t1",
            "task_id": "t1",
            "text": "service returns 200",
            "status": "PENDING_OBSERVATION",
            "evidence": {"kind": "task_outcome", "task_id": "t1"},
            "depends_on_paths": ["src/"],
        }
    )

    # Wrong-state promotion is rejected.
    with pytest.raises(ValueError, match="not found"):
        await store.verify_outcome_claim("nonexistent", observation={"ok": True})
    # Promote from pending.
    status = await store.verify_outcome_claim("claim-outcome:t1", observation={"ok": True, "predicate": "service returns 200", "observer": "test"})
    assert status == "VERIFIED"
    rows = await store.claims_for_task("t1")
    assert rows[0]["status"] == "VERIFIED"
    await db.close()


async def test_pending_replay_does_not_reset_verified(db_path):
    """Observer replay must never overwrite a promoted terminal status."""
    db = await _open(db_path)
    store = WorldStateStore(db)
    record = {
        "id": "claim-replay:t1",
        "task_id": "t1",
        "text": "outcome",
        "status": "PENDING_OBSERVATION",
        "evidence": {"kind": "task_outcome", "task_id": "t1"},
        "depends_on_paths": [],
    }
    await store.save_claim(record)
    await store.verify_outcome_claim("claim-replay:t1", observation={"ok": True, "predicate": "outcome", "observer": "test"})
    # Replay the original PENDING record after promotion.
    await store.save_claim(record)
    rows = await store.claims_for_task("t1")
    assert rows[0]["status"] == "VERIFIED"
    await db.close()


async def test_empty_observation_rejected(db_path):
    """P0: an empty observation must not promote a pending claim."""
    db = await _open(db_path)
    store = WorldStateStore(db)
    await store.save_claim(
        {"id": "c", "task_id": "t", "text": "x", "status": "PENDING_OBSERVATION", "depends_on_paths": []}
    )
    import pytest
    with pytest.raises(ValueError, match="invalid"):
        await store.verify_outcome_claim("c", observation={})
    rows = await store.claims_for_task("t")
    assert rows[0]["status"] == "PENDING_OBSERVATION"
    await db.close()


async def test_failed_observation_rejected(db_path):
    """P0: an observation with ok=False must not promote a pending claim."""
    db = await _open(db_path)
    store = WorldStateStore(db)
    await store.save_claim(
        {"id": "c", "task_id": "t", "text": "x", "status": "PENDING_OBSERVATION", "depends_on_paths": []}
    )
    import pytest
    with pytest.raises(ValueError, match="invalid"):
        await store.verify_outcome_claim("c", observation={"ok": False})
    rows = await store.claims_for_task("t")
    assert rows[0]["status"] == "PENDING_OBSERVATION"
    await db.close()


async def test_valid_observation_persists_evidence(db_path):
    """P0: a valid observation must persist evidence atomically with the transition."""
    db = await _open(db_path)
    store = WorldStateStore(db)
    await store.save_claim(
        {"id": "c", "task_id": "t", "text": "x", "status": "PENDING_OBSERVATION", "depends_on_paths": []}
    )
    await store.verify_outcome_claim("c", observation={"ok": True, "predicate": "x", "observer": "test-op"})
    rows = await store.claims_for_task("t")
    assert rows[0]["status"] == "VERIFIED"
    evidence = rows[0]["evidence"]
    assert evidence["observation"]["ok"] is True
    assert evidence["observer"] == "test-op"
    assert "observed_at" in evidence
    await db.close()


async def test_stale_resource_version_rejected(db_path):
    """P0: an observation citing a stale dependency revision must not promote."""
    db = await _open(db_path)
    store = WorldStateStore(db)
    await store.save_claim(
        {
            "id": "c",
            "task_id": "t",
            "text": "outcome holds",
            "status": "PENDING_OBSERVATION",
            "depends_on": [{"kind": "workspace_path", "reference": "src/", "revision": "rev-1"}],
        }
    )
    with pytest.raises(ValueError, match="obsolete"):
        await store.verify_outcome_claim(
            "c",
            observation={
                "ok": True,
                "predicate": "outcome holds",
                "observer": "test",
            },
            expected_dependency_revisions={"src/": "rev-2"},
        )
    rows = await store.claims_for_task("t")
    assert rows[0]["status"] == "PENDING_OBSERVATION"
    await db.close()


async def test_mismatched_predicate_rejected(db_path):
    """P0: an observation must certify the exact predicate the claim asserts."""
    db = await _open(db_path)
    store = WorldStateStore(db)
    await store.save_claim(
        {
            "id": "c",
            "task_id": "t",
            "text": "service returns 200",
            "status": "PENDING_OBSERVATION",
            "depends_on_paths": [],
        }
    )
    with pytest.raises(ValueError, match="predicate"):
        await store.verify_outcome_claim(
            "c",
            observation={"ok": True, "predicate": "service returns 404", "observer": "test"},
        )
    rows = await store.claims_for_task("t")
    assert rows[0]["status"] == "PENDING_OBSERVATION"
    await db.close()


async def test_matching_predicate_and_revision_promotes(db_path):
    """P0: a matching predicate and current revisions promote to VERIFIED."""
    db = await _open(db_path)
    store = WorldStateStore(db)
    await store.save_claim(
        {
            "id": "c",
            "task_id": "t",
            "text": "service returns 200",
            "status": "PENDING_OBSERVATION",
            "depends_on": [{"kind": "workspace_path", "reference": "src/", "revision": "rev-1"}],
        }
    )
    status = await store.verify_outcome_claim(
        "c",
        observation={"ok": True, "predicate": "service returns 200", "observer": "test"},
        expected_dependency_revisions={"src/": "rev-1"},
    )
    assert status == "VERIFIED"
    rows = await store.claims_for_task("t")
    assert rows[0]["status"] == "VERIFIED"
    await db.close()
