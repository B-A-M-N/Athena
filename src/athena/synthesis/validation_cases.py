"""Per-group checks over a generated capability's validation evidence.

Split out of :class:`~athena.synthesis.verifier.GeneratedCapabilityVerifier`
at a real ownership boundary: the verifier owns the review verdict; this
module owns the arithmetic over one group's declared cases.

Every check is fail-closed and the declared totals are cross-checked against
the case list, because a self-reported `cases_passed` that disagrees with the
actual cases is not evidence.  A group with no cases at all fails: "no
negative input boundary is proven" is a finding, not a pass.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "SANDBOX_EFFECT_CEILING",
    "check_derived_proof_corpus",
    "check_negative_cases",
    "check_positive_cases",
    "check_sandbox_ceiling",
    "semantic_warning",
    "check_serializable",
    "count_passing",
]


def count_passing(cases: Any) -> int:
    """Number of case records that actually report passing."""
    if not isinstance(cases, (list, tuple)):
        return 0
    return sum(1 for item in cases if isinstance(item, dict) and item.get("passed") is True)


def _all_passed(cases: Any) -> bool:
    return (
        isinstance(cases, (list, tuple))
        and bool(cases)
        and all(isinstance(item, dict) and item.get("passed") is True for item in cases)
    )


def check_positive_cases(validation: dict[str, Any]) -> str | None:
    """Return a failure reason when a positive validation case is unproven."""
    details = validation.get("details") or ()
    if (
        not _all_passed(details)
        or int(validation.get("cases_total") or 0) != len(details)
        or int(validation.get("cases_passed") or 0) != count_passing(details)
    ):
        return "a positive validation case is not proven"
    return None


def check_negative_cases(validation: dict[str, Any]) -> str | None:
    """Return a failure reason when the negative input boundary is unproven."""
    negative = validation.get("negative_cases") or ()
    if (
        not _all_passed(negative)
        or int(validation.get("negative_cases_total") or 0) != len(negative)
        or int(validation.get("negative_cases_passed") or 0) != count_passing(negative)
    ):
        return "negative input boundary is not proven"
    return None


def check_derived_proof_corpus(validation: dict[str, Any]) -> str | None:
    """Return a failure reason when a derived proof case failed execution."""
    derived = validation.get("derived_proof_corpus")
    if not isinstance(derived, dict):
        return None
    derived_cases = derived.get("cases") or ()
    if any(
        not isinstance(item, dict) or item.get("analyzer_status") == "failed"
        for item in derived_cases
    ):
        return "a derived proof case failed behavioral execution"
    return None


#: Effects a generated capability may carry.  Anything wider escapes the
#: task-local sandbox and must be rejected before promotion is even possible.
SANDBOX_EFFECT_CEILING = frozenset({"READ_LOCAL", "EXECUTE"})


def check_sandbox_ceiling(effects: Any) -> str | None:
    """Return a failure reason when effective effects widen the sandbox."""
    if not {str(value) for value in effects}.issubset(SANDBOX_EFFECT_CEILING):
        return "effective effects widen the generated sandbox ceiling"
    return None


def check_serializable(capability: Any) -> str | None:
    """Return a failure reason when the evidence cannot be serialized.

    A generated record that cannot be written durably cannot be promoted, so
    this is a verification failure rather than a logging concern.
    """
    import json

    try:
        to_record = getattr(capability, "to_record", None)
        record = to_record() if callable(to_record) else vars(capability)
        json.dumps(record, sort_keys=True, default=str)
    except (TypeError, ValueError) as exc:
        return f"validation evidence is not serializable: {exc}"
    return None


def semantic_warning(validation: dict[str, Any]) -> list[str]:
    """Advisory findings that do not by themselves fail the review.

    Execution/contract evidence without an independent semantic oracle is a
    real gap in assurance, but it is a warning rather than a refusal: the
    behavioral evidence may still be sufficient, and promotion decisions
    belong to a separate authority.

    A malformed semantic block is treated as absent rather than raising: a
    reviewer that crashes on bad evidence is worse than one that reports the
    evidence as unverified.
    """
    semantic = semantic_verification(validation)
    if int(semantic.get("verified_cases") or 0) < 1:
        return [
            "validation contains execution/contract evidence but no independent semantic oracle"
        ]
    return []


def semantic_verification(validation: dict[str, Any]) -> dict[str, Any]:
    """The semantic oracle block, normalized for the review record."""
    semantic = validation.get("semantic_verification") or {}
    return dict(semantic) if isinstance(semantic, dict) else {}
