"""Neutral contract for the kernel's advisory strategy-selection record.

Split out of :mod:`athena.protocol.context` at a real ownership boundary:
context.py owns the contracts describing *what a caller attaches to a
context*, while this module owns the measurement record the kernel writes
when it picks between speculative and sequential execution routes.

The record is evidence, never authority. It records which route was chosen,
what the alternatives were, and what the uncertainty and rollback posture
looked like -- it does not authorize the route or promote a candidate. That
distinction is why it is a record type rather than a decision function.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping

__all__ = ["StrategySelectionRecord"]


@dataclass(frozen=True)
class StrategySelectionRecord:
    """Evidence for the kernel's advisory strategy choice.

    The record compares speculative and sequential routes against the same
    bounded task evidence. It is a measurement record, not authority to run
    either route or promote a candidate.
    """

    selected_route: str
    selected_by: str
    uncertainty: str
    viable_alternatives: tuple[str, ...]
    estimated_validation_cost: float
    available_budget: Mapping[str, Any]
    rollback_feasible: bool
    critical_path_effect: str
    workspace_baseline: Mapping[str, Any]
    acceptance_criteria: tuple[str, ...]
    evidence: tuple[str, ...] = ()

    def to_record(self) -> dict[str, Any]:
        return {
            "selected_route": self.selected_route,
            "selected_by": self.selected_by,
            "uncertainty": self.uncertainty,
            "viable_alternatives": list(self.viable_alternatives),
            "estimated_validation_cost": round(float(self.estimated_validation_cost), 6),
            "available_budget": dict(self.available_budget),
            "rollback_feasible": self.rollback_feasible,
            "critical_path_effect": self.critical_path_effect,
            "workspace_baseline": dict(self.workspace_baseline),
            "acceptance_criteria": list(self.acceptance_criteria),
            "evidence": list(self.evidence),
        }
