import pytest

from athena.fusion.comparison import ComparisonLifecycle


def _experiment(proposal, differentiator, requirements=("behavior",), cost=1.0):
    return {
        "proposal": proposal,
        "differentiator": differentiator,
        "target_requirements": list(requirements),
        "expected_diagnostic_value": f"distinguish {differentiator}",
        "estimated_verification_cost": cost,
    }


def test_experiment_planner_rejects_duplicate_proposals_before_execution():
    proposal = [{"capability_id": "fs", "arguments": {"operation": "read"}}]
    with pytest.raises(ValueError, match="duplicates another proposal"):
        ComparisonLifecycle.plan_experiments(
            [_experiment(proposal, "first"), _experiment(proposal, "second")]
        )


def test_experiment_planner_rejects_duplicate_hypotheses():
    with pytest.raises(ValueError, match="duplicates another hypothesis"):
        ComparisonLifecycle.plan_experiments(
            [
                _experiment(
                    [{"capability_id": "fs", "arguments": {"path": "a"}}],
                    "same hypothesis",
                ),
                _experiment(
                    [{"capability_id": "fs", "arguments": {"path": "b"}}],
                    "SAME HYPOTHESIS",
                ),
            ]
        )


def test_experiment_planner_prioritizes_requirements_then_diagnostic_value_per_cost():
    planned = ComparisonLifecycle.plan_experiments(
        [
            _experiment(
                [{"capability_id": "fs", "arguments": {"path": "a"}}],
                "broad",
                ("one", "two", "three"),
                5.0,
            ),
            _experiment(
                [{"capability_id": "fs", "arguments": {"path": "b"}}],
                "cheap",
                ("one",),
                0.1,
            ),
        ]
    )
    assert [item["differentiator"] for item in planned] == ["broad", "cheap"]
