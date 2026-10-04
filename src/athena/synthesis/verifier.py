"""Independent deterministic review of generated-capability evidence."""

from __future__ import annotations

from typing import Any

from athena.synthesis import validation_cases as _cases


class GeneratedCapabilityVerifier:
    """Review validation receipts without owning promotion or execution.

    Every check is fail-closed, and the verdict carries no promotion
    authority of its own.
    """

    @staticmethod
    def review(capability: Any) -> dict[str, Any]:
        failures: list[str] = []
        validation = capability.validation if isinstance(capability.validation, dict) else {}
        if validation.get("all_passed") is not True:
            failures.append("behavioral validation is not fully passing")
        checks = (
            _cases.check_positive_cases(validation),
            _cases.check_negative_cases(validation),
            _cases.check_derived_proof_corpus(validation),
            _cases.check_sandbox_ceiling(capability.effective_effects),
            _cases.check_serializable(capability),
        )
        failures.extend(reason for reason in checks if reason is not None)
        return {
            "role": "generated_verifier",
            "passed": not failures,
            "failures": failures,
            "warnings": _cases.semantic_warning(validation),
            "semantic_verification": _cases.semantic_verification(validation),
            "promotion_authority": False,
        }


__all__ = ["GeneratedCapabilityVerifier"]
