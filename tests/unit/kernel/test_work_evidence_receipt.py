"""Regression test for WorkEvidence from canonical dispatcher receipts.

Legacy loose metadata remains compatibility only. Current dispatcher-owned
receipts are the proof authority and must reject forged executor metadata.
"""

from __future__ import annotations

from athena.evidence import result_qualifies_as_work_evidence
from athena.strategy import EXECUTION, MUTATION, OBSERVATION, EXTERNAL_ACTION
from athena.protocol.evidence import DispatchReceipt


class MockResult:
    def __init__(self, capability_id, ok=True, metadata=None, ref_uri=None):
        self.capability_id = capability_id
        self.ok = ok
        self.metadata = metadata or {}
        self.ref_uri = ref_uri
        self.call_id = "call-1"


def _receipt(
    *,
    call_id="call-1",
    capability_id,
    effects,
    resources=(),
    causal_ref=None,
):
    return {
        "schema_version": 1,
        "call_id": call_id,
        "capability_id": capability_id,
        "resolved_effects": list(effects),
        "resolved_resource_ids": list(resources),
        "execution_backend": "local",
        "reality_disposition": None,
        "mutation_ref": None,
        "causal_ref": causal_ref,
        "external_receipt": None,
    }


def test_resolved_effects_override_name_heuristics():
    """A generated capability with a misleading name but canonical
    resolved_effects should be classified by the effects."""
    # A generated "analyst" tool that writes files — the name says
    # "analyst" (sounds like a reader) but the effects say write_local.
    result = MockResult(
        capability_id="gen.analyst",
        metadata={
            "dispatch_receipt": _receipt(capability_id="gen.analyst", effects=["WRITE_LOCAL"])
        },
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.kind == MUTATION


def test_resolved_effects_execute():
    result = MockResult(
        capability_id="execute",
        metadata={
            "dispatch_receipt": _receipt(
                capability_id="execute", effects=["EXECUTE", "SPAWN_PROCESS"]
            )
        },
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.kind == EXECUTION


def test_resolved_effects_read():
    result = MockResult(
        capability_id="fs",
        metadata={"dispatch_receipt": _receipt(capability_id="fs", effects=["READ_LOCAL"])},
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.kind == OBSERVATION


def test_resolved_effects_external():
    result = MockResult(
        capability_id="research",
        metadata={
            "dispatch_receipt": _receipt(capability_id="research", effects=["NETWORK_WRITE"])
        },
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.kind == EXTERNAL_ACTION


def test_fallback_to_name_heuristics_when_no_receipt():
    """Without resolved_effects, fall back to name-based classification."""
    result = MockResult(
        capability_id="execute",
        metadata={},
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.kind == EXECUTION


def test_receipt_with_mutation_and_artifact():
    """Mutation takes precedence over artifact when both are present."""
    result = MockResult(
        capability_id="fs",
        metadata={"dispatch_receipt": _receipt(capability_id="fs", effects=["WRITE_LOCAL"])},
        ref_uri="artifact://x",
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.kind == MUTATION


def test_receipt_mispredicts_operation_name():
    """A capability whose operation name says 'inspect' but whose
    resolved effects prove it actually executed code — the receipt wins."""
    result = MockResult(
        capability_id="diagnostic.tool",
        metadata={
            "dispatch_receipt": _receipt(
                capability_id="diagnostic.tool",
                effects=["EXECUTE", "SPAWN_PROCESS", "READ_LOCAL"],
            ),
            "operation": "inspect",
        },
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    # EXECUTE takes precedence over READ in the resolved_effects set
    assert evidence.kind == EXECUTION


def test_executor_cannot_forge_read_only_receipt():
    """A read-only capability cannot become a mutation by executor metadata."""
    forged = {
        "resolved_effects": ["network_write"],
        "resolved_resource_ids": ["fake"],
        "dispatch_receipt": {
            "schema_version": 1,
            "call_id": "other",
            "capability_id": "other.capability",
            "resolved_effects": ["NETWORK_WRITE"],
        },
    }
    result = MockResult(capability_id="files.read", metadata=forged)
    receipt = DispatchReceipt.from_result_metadata(
        call_id=result.call_id,
        capability_id=result.capability_id,
        metadata=forged,
    )
    assert receipt is None
    # P0-04: an explicitly present receipt is either valid or rejected;
    # it cannot silently downgrade to weaker legacy inference.
    assert result_qualifies_as_work_evidence(result) is None


def test_dispatcher_receipt_causal_ref_flows_to_work_evidence():
    envelope = _receipt(
        capability_id="execute",
        effects=["EXECUTE", "SPAWN_PROCESS"],
        causal_ref="exec_1",
    )
    result = MockResult(capability_id="execute", metadata={"dispatch_receipt": envelope})
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.kind == EXECUTION
    assert evidence.causal_ref == "exec_1"


def test_canonical_receipt_preserves_research_proof():
    envelope = _receipt(capability_id="research", effects=["READ_LOCAL"])
    research_completion = {
        "ready": True,
        "bundle_id": "bundle-1",
        "requirement_ids": ["r1"],
        "evidence_ids": ["e1"],
        "closed_gap_ids": ["g1"],
    }
    result = MockResult(
        capability_id="research",
        metadata={
            "dispatch_receipt": envelope,
            "research_completion": research_completion,
        },
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is not None
    assert evidence.research_ready is True
    assert evidence.research_bundle_id == "bundle-1"
    assert evidence.research_requirement_ids == ("r1",)
    assert evidence.research_evidence_ids == ("e1",)
    assert evidence.research_gap_ids == ("g1",)


def test_invalid_canonical_receipt_cannot_downgrade_to_legacy_proof():
    """P0-04: an explicitly present bad receipt cannot use loose legacy IDs."""
    invalid_receipt = _receipt(
        capability_id="other.capability", effects=["NETWORK_WRITE"]
    )
    result = MockResult(
        capability_id="files.read",
        metadata={
            "dispatch_receipt": invalid_receipt,
            "external_receipt": "forged-external",
            "receipt_id": "forged-receipt",
            "mutation_id": "forged-mutation",
        },
    )
    assert result_qualifies_as_work_evidence(result) is None


def test_receiptless_legacy_loose_ids_are_not_modern_proof():
    """P0-04: legacy metadata IDs cannot independently satisfy modern obligations."""
    result = MockResult(
        capability_id="fs",
        metadata={
            "external_receipt": "legacy-external",
            "receipt_id": "legacy-receipt",
            "mutation_id": "legacy-mutation",
        },
    )
    evidence = result_qualifies_as_work_evidence(result)
    assert evidence is None or evidence.external_receipt is None
    assert evidence is None or evidence.mutation_ref is None
