"""Promotion eligibility gates for a validated synthetic capability.

Split out of :class:`~athena.synthesis.promotion.Promotion` at a real
ownership boundary: promotion owns *performing* a promotion; this module owns
deciding whether one is allowed at all.

The gates exist because **promotion must never turn a task-only proof into a
project- or user-scope proof merely by changing metadata.** Widening a
capability's lifetime and visibility is strictly harder than the task it came
from, so every gate here demands evidence at the *target* tier rather than
reusing what the task already proved:

* the capability must exist and be executable -- otherwise there is nothing to
  promote, and saying so is a refusal, not an error;
* the promotion proof must already hold at the target tier;
* if the capability declares evidence dependencies, the research evidence must
  be ``CURRENT``. A stale or absent bundle means the dependency it was built
  against may no longer hold;
* the source itself must pass the target tier's checks.

Every failure returns ``False`` with a log line rather than raising. A caller
asking to promote something not-yet-promotable is a normal outcome, not an
error to propagate into a task.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

__all__ = ["check_promotion_eligible"]

_logger = logging.getLogger("athena.synthesis")


def check_promotion_eligible(
    *,
    cap: Any,
    cap_id: str,
    executor: Any,
    promotion_tier: Any,
    proof_error: str | None,
    validate_source: Any,
) -> tuple[Any | None, str | None]:
    """Return ``(source_validation, refusal_reason)`` for a promotion attempt.

    ``source_validation`` is non-``None`` only when promotion may proceed. A
    refusal reason is returned instead of raising: an ineligible capability is
    a normal answer, not an error for the task to trip over.
    """
    if cap is None or executor is None:
        return None, "unknown or not executable"
    if proof_error is not None:
        return None, proof_error
    if cap.evidence_dependencies:
        evidence = cap.validation.get("evidence")
        if not isinstance(evidence, Mapping) or evidence.get("status") != "CURRENT":
            return None, "no current evidence proof"
    source_validation = validate_source(cap.code, tier=promotion_tier)
    if not source_validation.passed:
        return None, f"failed {promotion_tier.value} source checks"
    return source_validation, None
