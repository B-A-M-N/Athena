"""Task-class reliability falls back to the role aggregate (item 12)."""

from __future__ import annotations

from athena.models.reliability import MIN_TASK_SAMPLES, task_class_stats


class _Info:
    provider = "prov"
    id = "model_1"


def test_exact_class_over_threshold_is_authoritative():
    exact = (MIN_TASK_SAMPLES, MIN_TASK_SAMPLES, 100.0)
    role = (50, 40, 500.0)
    stats = {
        ("prov", "model_1", "primary", "coding"): exact,
        ("prov", "model_1", "primary", ""): role,
    }
    result = task_class_stats(_Info(), stats, "primary", "coding")
    assert result == exact


def test_under_threshold_falls_back_to_role_aggregate():
    under = (3, 3, 30.0)
    role = (50, 40, 500.0)
    stats = {
        ("prov", "model_1", "primary", "coding"): under,
        ("prov", "model_1", "primary", ""): role,
    }
    result = task_class_stats(_Info(), stats, "primary", "coding")
    assert result == role


def test_no_exact_class_returns_role_aggregate():
    role = (50, 40, 500.0)
    stats = {
        ("prov", "model_1", "primary", ""): role,
    }
    result = task_class_stats(_Info(), stats, "primary", "coding")
    assert result == role
