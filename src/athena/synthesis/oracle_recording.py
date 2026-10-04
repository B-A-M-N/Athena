"""Recording an oracle receipt against a generated candidate.

Split out of :class:`~athena.synthesis.engine.SynthesisEngine` at a real
ownership boundary: the engine owns candidate lifecycle; this module owns
reconciling a governed verification certificate with the exact candidate and
observed result.

The binding contract is what makes oracle verification worth anything:

* **the certificate must be issued by the governed path and must pass** --
  a model-authored validation field can never satisfy this;
* **the certificate must be bound to this exact result**, checked field by
  field across capability family, revision, post-static-validation code hash,
  input-schema hash, and result digest;
* **an operator assertion is refused here** -- it belongs to the operator
  evidence path, not to a generated candidate's own proof.

Only a receipt that matches a specific validation case marks that case
semantically verified, so the resulting `verified_cases` count reflects real
coverage rather than an optimistic total.
"""

from __future__ import annotations

import hashlib
import json
from typing import Any

from athena.synthesis.oracle_receipts import OracleOrigin, issue_oracle_receipt, matching_receipt

__all__ = ["record_verified_oracle_receipt"]


def record_verified_oracle_receipt(
    engine: Any,
    cap: Any,
    case: Any,
    result: Any,
    certificate: Any,
    *,
    code_hash: str,
) -> None:
    """Record a governed oracle receipt against one generated candidate."""
    record = certificate.to_record() if hasattr(certificate, "to_record") else dict(certificate)
    valid = certificate.valid() if hasattr(certificate, "valid") else False
    if not valid or record.get("passed") is not True:
        raise ValueError("oracle receipt requires a valid passing verification certificate")
    expected = {
        "capability_family": cap.family_id,
        "capability_revision": cap.revision,
        "code_hash": code_hash,
        "input_schema_hash": hashlib.sha256(
            json.dumps(dict(cap.input_schema), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        "result_digest": hashlib.sha256(
            json.dumps(
                result, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str
            ).encode()
        ).hexdigest(),
    }
    if any(record.get(key) != value for key, value in expected.items()):
        raise ValueError("verification certificate is not bound to this oracle result")
    origin = OracleOrigin(str(record.get("source_origin") or ""))
    if origin is OracleOrigin.OPERATOR_ASSERTION:
        raise ValueError("operator assertions require the operator evidence path")
    receipt = issue_oracle_receipt(
        cap,
        case,
        origin=origin,
        source_id=str(record.get("source_id") or ""),
        source_revision=str(record.get("source_revision") or ""),
        result=result,
        expected_implementation_hash=expected["code_hash"],
    )
    if receipt not in cap.oracle_receipts:
        cap.oracle_receipts = (*cap.oracle_receipts, receipt)
    cases = list(cap.validation_cases or [])
    details = list(cap.validation.get("details") or ())
    verified_cases = 0
    for index, detail in enumerate(details):
        if index >= len(cases) or not isinstance(detail, dict) or detail.get("passed") is not True:
            continue
        if matching_receipt(cap, cases[index], detail.get("value"), receipt):
            detail["semantic_verification"] = True
            detail["verification_category"] = "behavioral_oracle"
            detail["verification_source"] = receipt.origin.value
            detail["oracle_receipt_id"] = receipt.receipt_id
            verified_cases += 1
    if verified_cases:
        semantic = dict(cap.validation.get("semantic_verification") or {})
        semantic.update(
            {
                "verified_cases": verified_cases,
                "unverified_cases": max(len(details) - verified_cases, 0),
                "promotion_required": True,
                "status": "verified",
                "authority": "service_issued_receipt",
            }
        )
        cap.validation["semantic_verification"] = semantic
        cap.validation["details"] = details
        cap.validation["oracle_receipts"] = [item.to_record() for item in cap.oracle_receipts]
        cap.lifecycle_state = "VALIDATED" if cap.validation.get("all_passed") else "REJECTED"
