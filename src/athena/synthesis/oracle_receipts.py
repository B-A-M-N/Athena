"""Service-issued receipts for independent generated-capability oracles."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from enum import StrEnum
from typing import Any

__all__ = ["OracleOrigin", "OracleReceipt", "case_digest", "issue_oracle_receipt"]


class OracleOrigin(StrEnum):
    """Origins that may independently determine expected behavior."""

    OPERATOR_ASSERTION = "operator_assertion"
    TRUSTED_REPOSITORY_TEST = "trusted_repository_test"
    VERIFIED_REFERENCE = "verified_reference_implementation"
    INDEPENDENT_EXTERNAL_RESULT = "independently_captured_external_result"


def _canonical(value: object) -> bytes:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
        default=str,
    ).encode()


def case_digest(case: Mapping[str, object]) -> str:
    """Bind a receipt to input and expected behavior, never its claimed origin."""
    behavioral = {
        key: value
        for key, value in case.items()
        if key
        not in {
            "behavioral_oracle",
            "independent",
            "oracle_receipt",
            "oracle_source",
            "provenance",
            "source",
        }
    }
    return hashlib.sha256(_canonical(behavioral)).hexdigest()


def result_digest(value: object) -> str:
    """Digest an observed result for exact receipt/result reconciliation."""
    return hashlib.sha256(_canonical(value)).hexdigest()


@dataclass(frozen=True)
class OracleReceipt:
    """Immutable proof that a trusted source established one oracle case."""

    receipt_id: str
    origin: OracleOrigin
    source_id: str
    source_revision: str
    case_digest: str
    implementation_hash: str
    expected_implementation_hash: str
    input_schema_hash: str
    family_id: str
    revision: int
    result_digest: str

    def to_record(self) -> dict[str, Any]:
        record = asdict(self)
        record["origin"] = self.origin.value
        return record

    @classmethod
    def from_record(cls, record: Mapping[str, object]) -> "OracleReceipt":
        return cls(
            receipt_id=str(record["receipt_id"]),
            origin=OracleOrigin(str(record["origin"])),
            source_id=str(record["source_id"]),
            source_revision=str(record["source_revision"]),
            case_digest=str(record["case_digest"]),
            implementation_hash=str(record["implementation_hash"]),
            expected_implementation_hash=str(
                record.get("expected_implementation_hash") or record["implementation_hash"]
            ),
            input_schema_hash=str(record["input_schema_hash"]),
            family_id=str(record["family_id"]),
            revision=int(str(record["revision"])),
            result_digest=str(record["result_digest"]),
        )


def issue_oracle_receipt(
    capability: object,
    case: Mapping[str, object],
    *,
    origin: OracleOrigin,
    source_id: str,
    source_revision: str,
    result: object,
    expected_implementation_hash: str | None = None,
) -> OracleReceipt:
    """Issue a receipt from service-observed trusted evidence.

    This helper is intentionally absent from the model-facing synthesis
    schema. Callers must first establish and execute a trusted repository
    test, operator assertion, verified reference, or external result; merely
    declaring that origin inside a validation case has no effect.
    """
    origin = OracleOrigin(origin)
    if not source_id.strip() or not source_revision.strip():
        raise ValueError("oracle receipt requires source identity and revision")
    code = str(getattr(capability, "code", ""))
    input_schema = dict(getattr(capability, "input_schema", {}) or {})
    implementation_hash = hashlib.sha256(code.encode()).hexdigest()
    expected_implementation_hash = expected_implementation_hash or implementation_hash
    input_schema_hash = hashlib.sha256(_canonical(input_schema)).hexdigest()
    revision = int(str(getattr(capability, "revision", 1)))
    identity = {
        "family_id": str(getattr(capability, "family_id", "")),
        "revision": revision,
        "case_digest": case_digest(case),
        "implementation_hash": implementation_hash,
        "expected_implementation_hash": expected_implementation_hash,
        "input_schema_hash": input_schema_hash,
        "origin": origin.value,
        "source_id": source_id,
        "source_revision": source_revision,
        "result_digest": result_digest(result),
    }
    return OracleReceipt(
        receipt_id="oracle:" + hashlib.sha256(_canonical(identity)).hexdigest(),
        origin=origin,
        source_id=source_id,
        source_revision=source_revision,
        case_digest=str(identity["case_digest"]),
        implementation_hash=implementation_hash,
        expected_implementation_hash=str(expected_implementation_hash),
        input_schema_hash=input_schema_hash,
        family_id=str(identity["family_id"]),
        revision=revision,
        result_digest=str(identity["result_digest"]),
    )


def matching_receipt(
    capability: object,
    case: Mapping[str, object],
    result: object,
    receipt: OracleReceipt,
) -> bool:
    """Prove that one receipt covers the exact executed case and result."""
    code = str(getattr(capability, "code", ""))
    input_schema = dict(getattr(capability, "input_schema", {}) or {})
    return bool(
        receipt.case_digest == case_digest(case)
        and receipt.family_id == str(getattr(capability, "family_id", ""))
        and receipt.revision == int(getattr(capability, "revision", 1))
        and receipt.expected_implementation_hash == hashlib.sha256(code.encode()).hexdigest()
        and receipt.input_schema_hash == hashlib.sha256(_canonical(input_schema)).hexdigest()
        and receipt.result_digest == result_digest(result)
    )
