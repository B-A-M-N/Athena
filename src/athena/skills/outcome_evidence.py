"""Outcome classification and evidence accumulation for one skill revision.

Split out of :mod:`athena.skills.lifecycle` at a real ownership boundary:
the lifecycle decides WHEN an outcome is recorded; this module decides what
kind of outcome it is and what the accumulated evidence becomes.

Two distinctions are load-bearing and are kept explicit here:

* **Cancellation is preserved.** A cancelled run is neither a pass nor a
  failure; counting it either way would corrupt the reliability signal that
  drives future ranking.
* **Verification is separate from passing.** ``passed`` records whether the
  task succeeded; ``verified`` records whether its completion was proved.
  A skill that "worked" without proof is not the same as one that was
  verified, and the reliability score reflects only verified reuses.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from athena.protocol.messages import utcnow

__all__ = [
    "OutcomeClassification",
    "classify_outcome",
    "reliability_score",
    "accumulate_outcome",
]

#: Bounded history retained on the skill record.  Older entries live in the
#: durable ``skill_evidence`` rows; this is a ranking signal, not the archive.
MAX_OUTCOME_HISTORY = 32


class OutcomeClassification:
    """How one terminal task outcome bears on a skill revision."""

    __slots__ = ("cancelled", "evidence_key", "outcome_kind", "passed", "verified")

    def __init__(
        self,
        *,
        cancelled: bool,
        evidence_key: str,
        outcome_kind: str,
        passed: bool | None,
        verified: bool,
    ) -> None:
        self.cancelled = cancelled
        self.evidence_key = evidence_key
        self.outcome_kind = outcome_kind
        # A cancelled run has no pass/fail truth, so it is recorded as None
        # rather than being coerced into one of the two.
        self.passed = passed
        self.verified = verified


def classify_outcome(passed: bool, failure: Mapping[str, Any] | None) -> OutcomeClassification:
    """Classify one terminal outcome against a skill revision."""
    status = str((failure or {}).get("status") or "COMPLETE")
    cancelled = status.casefold() == "cancelled"
    verified = bool((failure or {}).get("verified", status == "COMPLETE"))
    if cancelled:
        return OutcomeClassification(
            cancelled=True,
            evidence_key="cancelled_reuses",
            outcome_kind="cancelled",
            passed=None,
            verified=verified,
        )
    if verified and passed:
        kind, key = "verification_passed", "verified_reuses"
    else:
        kind, key = "verification_failed", "failed_reuses"
    return OutcomeClassification(
        cancelled=False,
        evidence_key=key,
        outcome_kind=kind,
        passed=passed,
        verified=verified,
    )


def reliability_score(evidence: Mapping[str, Any]) -> float:
    """A bounded empirical reuse signal, never proposal confidence.

    Laplace-smoothed over verified and failed reuses only, so a single early
    observation cannot read as certainty and cancellations cannot inflate it.
    """
    passed = int(evidence.get("verified_reuses") or 0)
    failed = int(evidence.get("failed_reuses") or 0)
    total = passed + failed
    if total == 0:
        return 0.0
    return round(max(0.0, min(1.0, (passed + 0.5) / (total + 1.0))), 6)


def accumulate_outcome(
    evidence: dict[str, Any],
    classification: OutcomeClassification,
    *,
    version: int,
    task_id: str | None,
    failure: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Fold one classified outcome into the skill's accumulated evidence."""
    evidence[classification.evidence_key] = int(evidence.get(classification.evidence_key) or 0) + 1
    history = list(evidence.get("outcomes") or [])
    history.append(
        {
            "task_id": task_id,
            "passed": classification.passed,
            "cancelled": classification.cancelled,
            "verified": classification.verified,
            "failure": dict(failure or {}),
            "version": version,
            "at": utcnow().isoformat(),
        }
    )
    evidence["outcomes"] = history[-MAX_OUTCOME_HISTORY:]
    # Refinement is required once any failed reuse exists; it is a ranking
    # hint for the operator, not an automatic deactivation.
    evidence["refinement_required"] = bool(evidence.get("failed_reuses"))
    evidence["reliability"] = reliability_score(evidence)
    return evidence
