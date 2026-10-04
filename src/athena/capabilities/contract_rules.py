"""Contract-compatibility rules for generated-capability operations.

Split out of :mod:`athena.capabilities.synthesis_candidate_builder` at a real
ownership boundary: the builder assembles a candidate; this module owns whether
a requested contract change is *allowed* at all.

Three operations, three different rules, and the difference is the point:

* ``repair`` may **not** change the input or output contract. A repair fixes
  behavior without changing what the capability accepts or returns; silently
  widening or narrowing it during a repair would invalidate whatever the
  existing callers and validation cases assumed. The error names the operation
  that does allow it (``migrate_contract``) rather than just refusing.
* ``migrate_contract`` **requires** a change. Being asked to migrate while
  proposing the identical contract is a no-op that would consume a revision,
  so it is refused rather than accepted as a silent re-record.
* a **breaking** migration additionally requires explicit operator confirmation
  from a trusted caller. A model cannot request it -- ``origin is MODEL`` is
  refused even when the flag is set, because a model's self-assertion is not
  operator consent.

Every failure returns a reason rather than raising, so the caller gets a
normal capability result explaining what to change.
"""

from __future__ import annotations

from typing import Any

from athena.protocol.capabilities import CapabilityRequestOrigin

__all__ = ["check_contract_compatibility"]


def check_contract_compatibility(
    *,
    operation: str,
    compatibility: str,
    args: dict[str, Any],
    origin: Any,
    target_cap: Any,
    input_schema: dict[str, Any],
    output_schema_arg: Any,
    input_schema_arg: Any,
) -> str | None:
    """Return a refusal reason, or ``None`` when the contract change is allowed."""
    if operation == "migrate_contract" and compatibility not in {
        "backward_compatible",
        "breaking",
    }:
        return "compatibility must be backward_compatible or breaking"
    if operation == "migrate_contract" and compatibility == "breaking":
        if not bool(args.get("operator_confirmation")) or origin is CapabilityRequestOrigin.MODEL:
            return (
                "breaking contract migration requires explicit operator confirmation "
                "from a trusted caller"
            )
    if operation == "repair" and target_cap is not None:
        if input_schema_arg is not None and input_schema != dict(target_cap.input_schema):
            return "repair cannot change the input contract; use migrate_contract"
        if output_schema_arg is not None and dict(output_schema_arg) != dict(
            target_cap.output_schema or {}
        ):
            return "repair cannot change the output contract; use migrate_contract"
    if operation == "migrate_contract" and target_cap is not None:
        if input_schema == dict(target_cap.input_schema) and dict(output_schema_arg or {}) == dict(
            target_cap.output_schema or {}
        ):
            return "migrate_contract requires an explicit contract change"
    return None
