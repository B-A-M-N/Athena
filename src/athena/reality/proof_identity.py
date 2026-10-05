"""Proof-identity and criterion-reduction helpers for candidate verification.

Split out of :mod:`athena.reality.candidate_verification` at a real ownership
boundary: that module owns the verification service and when a candidate is
proven; this module owns how two proofs are compared and how a candidate's
criteria collapse into the smallest set that still proves it.

Two rules here are deliberate and easy to get wrong:

* **Typed provenance is the only authority on independence.** Command text
  never grants extra authority -- a verification command that *looks* rigorous
  is still ``declared`` unless its typed provenance says otherwise. Without
  that, a candidate could talk its way into independent evidence.
* **Deduplication keeps the stronger proof.** Two criteria that verify the
  same thing are one criterion, and which survives is decided by
  ``proof_subsumes``, not by ordering. A weaker proof must never displace a
  stronger one just because it was derived later.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.protocol.tasks import Criterion
from athena.verification.identity import proof_subsumes, verification_proof_id
from athena.verification.proof_independence import criterion_independence

__all__ = ["criterion_independence", "deduplicate_criteria", "impact_tests"]


def impact_tests(impact: Mapping[str, Any] | None) -> tuple[str, ...]:
    """Extract concrete test resources from a project-index impact record."""
    if not isinstance(impact, Mapping):
        return ()
    values = impact.get("affected_tests") or ()
    if not isinstance(values, (list, tuple, set)):
        return ()
    return tuple(sorted({str(value) for value in values if str(value).strip()}))


def deduplicate_criteria(criteria: tuple[Criterion, ...]) -> tuple[Criterion, ...]:
    """Keep one proof for equivalent checks, preferring stronger proofs."""
    output: list[Criterion] = []
    for criterion in criteria:
        verification = criterion.verification
        proof_id = (
            verification_proof_id(verification)
            if verification is not None
            else f"criterion:{criterion.id}"
        )
        existing_ids = [
            verification_proof_id(existing.verification)
            if existing.verification is not None
            else f"criterion:{existing.id}"
            for existing in output
        ]
        if any(proof_subsumes(existing_id, proof_id) for existing_id in existing_ids):
            continue
        output = [
            existing
            for existing, existing_id in zip(output, existing_ids)
            if not proof_subsumes(proof_id, existing_id)
        ]
        output.append(criterion)
    return tuple(output)
