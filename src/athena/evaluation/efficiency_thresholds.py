"""Declared efficiency dimensions compared between two evaluations.

Split out of :meth:`NeutralEvaluationHarness.efficiency_regressions` at a real
ownership boundary: the harness owns *running* an evaluation; this module owns
the regression thresholds and the comparison applied to a recorded pair.

Two properties are deliberate:

* **This judges efficiency only, never quality.** Every dimension below is a
  cost of doing the work -- latency, calls, tokens, approvals, operator
  interventions. None is a correctness signal, so a candidate that is better
  and slower fails here, while a candidate that is faster and wrong does not
  pass because of it.

* **Latency and cost are ratios; the rest are absolute deltas.** A latency
  regression is relative, because absolute latency is not comparable across
  cases and machines. A call-count regression is absolute, because one extra
  model call is one extra model call regardless of machine speed. Cost is a
  ratio *and* is only flagged when the baseline was non-zero, so a zero-cost
  baseline cannot produce a meaningless comparison.

The absolute-delta dimensions are a table rather than a chain of branches, so
the declared thresholds are enumerable in one place and a new dimension is one
row.
"""

from __future__ import annotations

from collections.abc import Mapping
from decimal import Decimal, InvalidOperation
from typing import Any

__all__ = ["efficiency_failures", "regression_dimensions"]

def regression_dimensions(
    *,
    max_prompt_token_delta: int,
    max_output_token_delta: int,
    max_capability_call_delta: int,
    max_synthesis_attempt_delta: int,
    max_delegation_delta: int,
    max_approval_delta: int,
    max_operator_intervention_delta: int,
) -> tuple[tuple[str, int, str], ...]:
    """The absolute-delta dimensions, as ``(key, max_delta, label)`` rows."""
    return (
        ("prompt_tokens", max_prompt_token_delta, "prompt-token"),
        ("output_tokens", max_output_token_delta, "output-token"),
        ("capability_calls", max_capability_call_delta, "capability-call"),
        ("synthesis_attempts", max_synthesis_attempt_delta, "synthesis-attempt"),
        ("delegation_count", max_delegation_delta, "delegation"),
        ("approvals", max_approval_delta, "approval"),
        ("operator_interventions", max_operator_intervention_delta, "operator-intervention"),
    )


def efficiency_failures(
    *,
    baseline: Mapping[str, Any],
    candidate: Mapping[str, Any],
    max_latency_ratio: float,
    max_cost_ratio: float,
    max_model_call_delta: int,
    max_tool_call_delta: int,
    dimensions: tuple[tuple[str, int, str], ...],
) -> list[str]:
    """Return one message per declared efficiency regression found."""
    failures: list[str] = []
    candidate_cases = candidate.get("cases") or [
        {"case": case_id, "systems": value.get("systems", {})}
        for case_id, value in (candidate.get("by_case") or {}).items()
        if isinstance(value, Mapping)
    ]
    for case in candidate_cases:
        case_id = str(case.get("case") or "")
        old = (baseline.get("by_case") or {}).get(case_id, {})
        new = (candidate.get("by_case") or {}).get(case_id, {})
        for system, current in (new.get("systems") or {}).items():
            previous = (old.get("systems") or {}).get(system)
            if not isinstance(previous, Mapping) or not isinstance(current, Mapping):
                continue
            if float(current.get("latency_ms") or 0) > max_latency_ratio * max(
                1.0, float(previous.get("latency_ms") or 0)
            ):
                failures.append(f"{case_id}/{system}: latency regression")
            for dimension, maximum_delta, label in (
                ("model_calls", max_model_call_delta, "model-call"),
                ("tool_calls", max_tool_call_delta, "tool-call"),
            ):
                if (
                    int(current.get(dimension) or 0) - int(previous.get(dimension) or 0)
                    > maximum_delta
                ):
                    failures.append(f"{case_id}/{system}: {label} regression")
            for dimension, maximum_delta, label in dimensions:
                if (
                    int(current.get(dimension) or 0) - int(previous.get(dimension) or 0)
                    > maximum_delta
                ):
                    failures.append(f"{case_id}/{system}: {label} regression")
            old_cost = _decimal(previous.get("cost_usd")) or Decimal("0")
            new_cost = _decimal(current.get("cost_usd")) or Decimal("0")
            if new_cost > old_cost * Decimal(str(max_cost_ratio)) and old_cost > 0:
                failures.append(f"{case_id}/{system}: cost regression")
    return failures


def _decimal(value: Any) -> Decimal | None:
    if value is None or value == "":
        return None
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError("evaluation cost_usd is not numeric") from exc
    if not parsed.is_finite() or parsed < 0:
        raise ValueError("evaluation cost_usd must be finite and non-negative")
    return parsed
