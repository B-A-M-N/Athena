"""Typed-evidence WorkNode migration and stale-transition semantics (item 4)."""

from __future__ import annotations

import pytest

from athena.tasks.work_graph import (
    EvidenceRef,
    TaskWorkGraph,
    WorkGraphError,
    WorkNodeStatus,
)


class _AuthoritativeResolver:
    """Test resolver that confirms a fixed set of receipts."""

    def __init__(self, verified_ids: set[str] | None = None):
        self._verified = verified_ids or set()

    def resolve(self, ref: EvidenceRef) -> str:
        if ref.source_id in self._verified:
            return "VERIFIED"
        return "UNVERIFIED"


class _AcceptAllResolver:
    def resolve(self, ref: EvidenceRef) -> str:
        return "VERIFIED"


def _graph_with_verified_milestone() -> TaskWorkGraph:
    graph = TaskWorkGraph("task_1")
    graph.initialize(objective="test objective", acceptance_criteria=("criterion",))
    graph.add_milestone("m1", title="milestone one")
    graph.activate("m1")
    ref = EvidenceRef(
        source_kind="verification_receipt",
        source_id="receipt_1",
        revision="rev_1",
        digest="digest_1",
        task_id="task_1",
        verification_status="VERIFIED",
    )
    graph.evidence_resolver = _AcceptAllResolver()
    graph.update("m1", status=WorkNodeStatus.VERIFIED, evidence_refs=(ref,))
    return graph


def test_typed_status_and_evidence_refs():
    graph = _graph_with_verified_milestone()
    node = graph.nodes["m1"]
    assert isinstance(node.status, WorkNodeStatus)
    assert node.status == WorkNodeStatus.VERIFIED
    assert all(isinstance(ref, EvidenceRef) for ref in node.evidence_refs)


def test_round_trip_preserves_typed_refs():
    graph = _graph_with_verified_milestone()
    restored = TaskWorkGraph.from_record(graph.to_record(), evidence_resolver=_AcceptAllResolver())
    node = restored.nodes["m1"]
    assert node.status == WorkNodeStatus.VERIFIED
    assert len(node.evidence_refs) == 1
    ref = node.evidence_refs[0]
    assert isinstance(ref, EvidenceRef)
    assert ref.source_id == "receipt_1"
    assert ref.revision == "rev_1"


def test_invalid_status_in_record_is_rejected():
    raw = {
        "schema_version": 2,
        "task_id": "task_1",
        "nodes": [
            {
                "node_id": "m1",
                "kind": "milestone",
                "title": "x",
                "status": "NOT_A_STATUS",
            }
        ],
    }
    with pytest.raises(WorkGraphError, match="unknown work node status"):
        TaskWorkGraph.from_record(raw)


def test_malformed_evidence_ref_is_rejected():
    raw = {
        "schema_version": 2,
        "task_id": "task_1",
        "nodes": [
            {
                "node_id": "m1",
                "kind": "milestone",
                "title": "x",
                "status": "PENDING",
                "evidence_refs": [{"source_kind": "", "source_id": ""}],
            }
        ],
    }
    with pytest.raises(WorkGraphError, match="malformed"):
        TaskWorkGraph.from_record(raw)


def test_verified_without_refs_rejected():
    graph = TaskWorkGraph("task_1")
    graph.initialize(objective="test", acceptance_criteria=())
    graph.add_milestone("m1", title="x")
    graph.activate("m1")
    with pytest.raises(WorkGraphError, match="requires resolved evidence"):
        graph.update("m1", status=WorkNodeStatus.VERIFIED)


def test_stale_transition_on_evidence_revision_change():
    graph = _graph_with_verified_milestone()
    # The cited receipt changes revision after verification: no authority
    # confirms it anymore, so the resolver fails closed to UNVERIFIED.
    graph.evidence_resolver = _AuthoritativeResolver()
    newly_stale = graph.stale_for_evidence_revision(("receipt_1",))
    assert newly_stale == ("m1",)
    assert graph.nodes["m1"].status == WorkNodeStatus.STALE


def test_stale_is_transitive_over_dependents():
    graph = _graph_with_verified_milestone()
    graph.add_milestone("m2", title="dependent", dependencies=("m1",))
    graph.activate("m2")
    ref2 = EvidenceRef(
        source_kind="verification_receipt",
        source_id="receipt_2",
        revision="rev_2",
        digest="digest_2",
        task_id="task_1",
        verification_status="VERIFIED",
    )
    graph.update("m2", status=WorkNodeStatus.VERIFIED, evidence_refs=(ref2,))
    # Only m1's receipt goes stale, but m2 depends on m1.
    graph.evidence_resolver = _AuthoritativeResolver()
    newly_stale = graph.stale_for_evidence_revision(("receipt_1",))
    assert set(newly_stale) == {"m1", "m2"}
    assert graph.nodes["m1"].status == WorkNodeStatus.STALE
    assert graph.nodes["m2"].status == WorkNodeStatus.STALE


def test_stale_node_reopens_via_in_progress():
    graph = _graph_with_verified_milestone()
    graph.evidence_resolver = _AuthoritativeResolver()
    graph.stale_for_evidence_revision(("receipt_1",))
    # A stale node can re-enter execution.
    updated = graph.update(
        "m1", status=WorkNodeStatus.IN_PROGRESS, diagnosis="revising after stale"
    )
    assert updated.status == WorkNodeStatus.IN_PROGRESS


def test_authoritative_resolver_overrides_serialized_status():
    """A resolver that says UNVERIFIED makes a VERIFIED node stale."""

    class _StaleResolver:
        def resolve(self, ref):
            return "UNVERIFIED"

    graph = _graph_with_verified_milestone()
    graph.evidence_resolver = _StaleResolver()
    # The resolver overrides the serialized VERIFIED.
    newly_stale = graph.stale_for_evidence_revision(("receipt_1",))
    assert newly_stale == ("m1",)


def test_authoritative_resolver_keeps_current_verification():
    class _CurrentResolver:
        def resolve(self, ref):
            return "VERIFIED"

    graph = _graph_with_verified_milestone()
    graph.evidence_resolver = _CurrentResolver()
    newly_stale = graph.stale_for_evidence_revision(("receipt_1",))
    assert newly_stale == ()


def test_validate_rejects_unresolved_verified_evidence():
    class _StaleResolver:
        def resolve(self, ref):
            return "UNVERIFIED"

    graph = _graph_with_verified_milestone()
    graph.evidence_resolver = _StaleResolver()
    with pytest.raises(WorkGraphError, match="no longer verified"):
        graph._validate()


def test_from_record_without_resolver_requires_resolver_for_verified_semantics():
    """Serialized VERIFIED is not proof; kernel hydration supplies resolver.

    A plain record round trip preserves the graph projection but the test
    documents that resolver-backed production graphs must re-resolve.
    """
    record = _graph_with_verified_milestone().to_record()
    # Current-schema VERIFIED without a resolver must fail closed.
    with pytest.raises(WorkGraphError, match="requires evidence resolver"):
        TaskWorkGraph.from_record(record)
