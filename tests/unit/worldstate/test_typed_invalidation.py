"""Typed DependencyRef invalidation authority (item 5)."""

from __future__ import annotations

from athena.worldstate.core import ClaimRegistry, DependencyChange
from athena.worldstate.dependencies import DependencyKind, DependencyRef


def test_artifact_revision_change_makes_claim_stale():
    reg = ClaimRegistry()
    claim = reg.record(
        text="artifact processed",
        evidence={},
        task_id="t1",
        depends_on=(DependencyRef.artifact("art_1", digest="abc123"),),
    )
    changes = [DependencyChange(DependencyKind.ARTIFACT, "art_1", digest="def456")]
    flipped = reg.invalidate_dependencies(changes)
    assert [c.id for c in flipped] == [claim.id]
    assert claim.status == "STALE"


def test_capability_result_digest_change_makes_claim_stale():
    reg = ClaimRegistry()
    claim = reg.record(
        text="result analyzed",
        evidence={},
        task_id="t1",
        depends_on=(DependencyRef.capability_result("call_1", digest="d1"),),
    )
    changes = [DependencyChange(DependencyKind.CAPABILITY_RESULT, "call_1", digest="d2")]
    flipped = reg.invalidate_dependencies(changes)
    assert [c.id for c in flipped] == [claim.id]


def test_environment_fingerprint_change_makes_claim_stale():
    reg = ClaimRegistry()
    claim = reg.record(
        text="environment stable",
        evidence={},
        task_id="t1",
        depends_on=(DependencyRef.environment("env_1"),),
    )
    changes = [DependencyChange(DependencyKind.ENVIRONMENT, "env_1")]
    flipped = reg.invalidate_dependencies(changes)
    assert [c.id for c in flipped] == [claim.id]


def test_same_revision_does_not_invalidate():
    reg = ClaimRegistry()
    claim = reg.record(
        text="current artifact",
        evidence={},
        task_id="t1",
        depends_on=(DependencyRef.artifact("art_1", digest="abc123"),),
    )
    changes = [DependencyChange(DependencyKind.ARTIFACT, "art_1", digest="abc123")]
    flipped = reg.invalidate_dependencies(changes)
    assert flipped == []
    assert claim.status == "VERIFIED"


def test_path_wrapper_constructs_typed_changes():
    reg = ClaimRegistry()
    claim = reg.record(
        text="path claim",
        evidence={},
        task_id="t1",
        depends_on=(DependencyRef.workspace_path("src/"),),
    )
    flipped = reg.invalidate_for_paths(["src/main.py"])
    assert [c.id for c in flipped] == [claim.id]


def test_research_evidence_invalidation():
    reg = ClaimRegistry()
    claim = reg.record(
        text="research conclusion",
        evidence={},
        task_id="t1",
        depends_on=(DependencyRef.research_evidence("ev_1", digest="r1"),),
    )
    changes = [DependencyChange(DependencyKind.RESEARCH_EVIDENCE, "ev_1", digest="r2")]
    flipped = reg.invalidate_dependencies(changes)
    assert [c.id for c in flipped] == [claim.id]
