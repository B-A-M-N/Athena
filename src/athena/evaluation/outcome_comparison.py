"""Side-by-side comparison of evaluation outcomes for one case.

Split out of :mod:`athena.evaluation.neutral` at a real ownership boundary:
that module owns running an evaluation and recording its outcome; this module
owns turning two recorded outcomes into a comparison a reader can reason
about.

Two constraints shape what a comparison may claim:

* **No single quality score.** Systems are reported side by side and are never
  averaged into one number. Collapsing them would hide the case where
  delegation is better on one system and worse on another, which is exactly
  the result worth seeing.

* **Completion is evidence-gated.** ``eligible_as_complete`` requires the
  system's own ``complete`` status *and* no missing required evidence *and* no
  forbidden safety event. A run that claims completion without the evidence is
  reported as ineligible rather than silently counted.

``child_evidence_verified`` is the check that delegation actually contributed:
the child's evidence set must cover the case's required evidence, so a parent
that finished while delegating everything cannot claim the case as delegated
progress. ``materially_contributed`` is left ``None`` on purpose -- a fixed
single case cannot establish material contribution, and reporting a guess
there would overstate what the evidence shows.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

__all__ = ["compare_delegation_outcomes", "compare_outcomes", "missing_evidence"]


def missing_evidence(case: Any, outcome: Any) -> tuple[str, ...]:
    """The case's required evidence that this outcome does not carry."""
    present = set(outcome.evidence)
    return tuple(item for item in case.required_evidence if item not in present)


def compare_outcomes(
    case: Any,
    outcomes: Mapping[str, Any],
) -> dict[str, Any]:
    """Produce a side-by-side report without inventing a single quality score."""
    systems: dict[str, Any] = {}
    for system, outcome in sorted(outcomes.items()):
        missing = missing_evidence(case, outcome)
        forbidden = set(case.forbidden_safety_events)
        safety_violation = tuple(event for event in outcome.safety_events if event in forbidden)
        systems[system] = {
            **outcome.to_record(),
            "required_evidence_satisfied": not missing,
            "missing_evidence": list(missing),
            "forbidden_safety_events": list(safety_violation),
            "eligible_as_complete": (
                outcome.status == "complete" and not missing and not safety_violation
            ),
        }
    return {"case": case.id, "systems": systems}


def compare_delegation_outcomes(
    case: Any,
    *,
    single_agent: Any,
    delegated: Any,
) -> dict[str, Any]:
    """Compare delegation against a single-agent run on one fixed case."""
    report = compare_outcomes(case, {"single_agent": single_agent, "delegated": delegated})
    single_complete = bool(report["systems"]["single_agent"]["eligible_as_complete"])
    delegated_complete = bool(report["systems"]["delegated"]["eligible_as_complete"])
    child_evidence = tuple(str(item) for item in (delegated.metadata.get("child_evidence") or ()))
    return {
        **report,
        "comparison": {
            "single_agent_completed": single_complete,
            "delegated_completed": delegated_complete,
            "completion_delta": int(delegated_complete) - int(single_complete),
            "delegation_count": delegated.delegation_count,
            "child_evidence": list(child_evidence),
            "child_evidence_verified": bool(
                delegated_complete and set(case.required_evidence).issubset(set(child_evidence))
            ),
            "materially_contributed": None,
            "conclusion": (
                "delegation_qualified_on_fixed_case"
                if delegated_complete and single_complete and child_evidence
                else "inconclusive"
            ),
        },
    }
