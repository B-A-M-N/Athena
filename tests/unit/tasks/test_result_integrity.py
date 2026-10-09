"""P1-04: proof-integrity decoding must distinguish corrupt elements."""

from __future__ import annotations

from athena.tasks.result_decoding import (
    ProofIntegrity,
    decode_artifact_refs_with_integrity,
    decode_context_refs_with_integrity,
    decode_mutation_refs_with_integrity,
    decode_result,
)


def test_syntactically_valid_context_array_with_bad_element_is_corrupt():
    raw = '[{"kind": "session", "ref": "ok"}, {"kind": "session"}]'
    refs, integrity = decode_context_refs_with_integrity(raw)
    assert refs == ()
    assert integrity is ProofIntegrity.CORRUPT


def test_non_mapping_context_element_is_corrupt():
    refs, integrity = decode_context_refs_with_integrity('["not-a-mapping"]')
    assert refs == ()
    assert integrity is ProofIntegrity.CORRUPT


def test_valid_context_refs_remain_valid():
    raw = '[{"kind": "session", "ref": "abc"}]'
    refs, integrity = decode_context_refs_with_integrity(raw)
    assert len(refs) == 1
    assert refs[0].ref == "abc"
    assert integrity is ProofIntegrity.VALID


def test_artifact_array_with_missing_uri_is_corrupt():
    raw = '[{"id": "a1"}]'
    refs, integrity = decode_artifact_refs_with_integrity(raw)
    assert refs == ()
    assert integrity is ProofIntegrity.CORRUPT


def test_mutation_array_with_missing_resource_is_corrupt():
    raw = '[{"id": "m1"}]'
    refs, integrity = decode_mutation_refs_with_integrity(raw)
    assert refs == ()
    assert integrity is ProofIntegrity.CORRUPT


def test_decode_result_reports_corrupt_evidence_integrity():
    row = {
        "id": "t1",
        "result_status": "COMPLETE",
        "status": "COMPLETE",
        "evidence": '[{"kind": "session"}]',  # missing ref
        "artifacts": "[]",
        "mutations": "[]",
        "unresolved": "[]",
        "usage": "{}",
    }
    result = decode_result(row)
    assert result is not None
    assert result.evidence == ()
    assert result.evidence_integrity == "CORRUPT"
    assert result.artifact_integrity == "VALID"
    assert result.mutation_integrity == "VALID"
