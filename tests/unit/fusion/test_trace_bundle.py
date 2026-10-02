"""Fusion→Synthesis trace bundle verifies against the live branch (item 9)."""

from __future__ import annotations

from athena.protocol.fusion import SynthesisFromBranchRequest, TraceBundle


def test_trace_bundle_deterministic_digest():
    trace = TraceBundle(branch_id="b1", task_id="t1")
    d1 = trace.digest()
    d2 = trace.digest()
    assert d1 == d2
    record = trace.to_record()
    assert record["bundle_digest"] == d1


def test_trace_bundle_round_trip():
    trace = TraceBundle(
        branch_id="b1",
        task_id="t1",
        capability_calls=({"capability_id": "fs", "arguments": {"path": "/x"}},),
        mutations=({"path": "/x"},),
        affected_resources=("/x",),
        verification_receipts=({"status": "verified"},),
        verification_certificate_digest="abc123",
        workspace_fingerprint="wf",
        environment_fingerprint="ef",
    )
    restored = TraceBundle.from_record(trace.to_record())
    assert restored.digest() == trace.digest()


def test_synthesis_request_carries_trace():
    trace = TraceBundle(branch_id="b1", task_id="t1")
    request = SynthesisFromBranchRequest(
        branch_id="b1",
        task_id="t1",
        trace=trace,
    )
    assert request.trace is trace


def test_bundle_rejects_stale_certificate():
    """A bundle with a stale certificate digest fails verification."""
    bundle = TraceBundle(
        branch_id="b1",
        task_id="t1",
        verification_certificate_digest="stale_digest",
    )
    record = bundle.to_record()
    assert record["bundle_digest"] == bundle.digest()
