"""Inheriting validation fixtures across generated-capability operations.

Split out of :mod:`athena.capabilities.synthesis_candidate_builder` at a real
ownership boundary: the builder assembles a candidate; this module owns which
proof cases carry across from a predecessor and which are dropped.

The rules encode what a fixture *is*:

* a repair inherits the target's existing cases, plus its regression and live
  failure cases -- that is the evidence the repair is supposed to address.
* cases marked ``resolved_by_revision`` are **dropped** from the inherited set.
  They were closed by a newer revision, and carrying them forward would
  re-assert an already-fixed failure as an open obligation.
* a backward-compatible migration inherits the predecessor's cases unchanged,
  because the old contract must keep working.
* anything else starts from only the requested cases.

Requested cases themselves are normalized before they get here: every
authority and provenance key is stripped and the source is restamped
``model_authored_draft``. A model cannot smuggle in ``independent`` or
``oracle_receipt`` by putting them in a fixture -- independent authority enters
only through the service-issued receipt seam.
"""

from __future__ import annotations

from typing import Any

__all__ = ["normalize_requested_cases", "inherit_validation_cases"]

#: Keys a caller may never set on a validation case.
_AUTHORITY_KEYS = frozenset(
    {
        "behavioral_oracle",
        "independent",
        "oracle_receipt",
        "oracle_source",
        "provenance",
    }
)


def normalize_requested_cases(args: dict[str, Any]) -> list[dict[str, Any]]:
    """Strip authority claims from requested cases and restamp their source."""
    return [
        {
            **{key: value for key, value in case.items() if key not in _AUTHORITY_KEYS},
            "source": "model_authored_draft",
        }
        for case in args.get("validation_cases") or []
    ]


def inherit_validation_cases(
    *,
    operation: str,
    compatibility: str,
    target_cap: Any,
    merge: Any,
    requested_cases: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return the validation cases a candidate of this operation should carry."""
    if operation == "repair":
        # guarded by the predecessor resolution at the call site
        inherited = [
            *(target_cap.validation_cases or []),
            *[
                case
                for case in (target_cap.validation.get("regression_cases") or [])
                if not case.get("resolved_by_revision")
            ],
            *[
                case
                for case in (target_cap.validation.get("live_failure_cases") or [])
                if not case.get("resolved_by_revision")
            ],
        ]
        return merge(inherited, requested_cases)
    if operation == "migrate_contract" and compatibility == "backward_compatible":
        predecessor_cases = list(target_cap.validation_cases or []) if target_cap else []
        return merge(predecessor_cases, requested_cases)
    return merge(requested_cases)
