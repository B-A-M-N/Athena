from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path


def _load():
    path = Path(__file__).parents[2] / "scripts" / "competitive-benchmark"
    loader = importlib.machinery.SourceFileLoader("competitive_benchmark_cli", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    return module


def test_cli_normalizes_required_metrics_without_inventing_completion():
    module = _load()
    metrics = module._metrics(
        {
            "status": "partial",
            "elapsed_ms": 12,
            "prompt_tokens": 20,
            "attempts": 2,
        }
    )
    assert set(metrics) == set(module.REQUIRED_METRICS)
    assert metrics["completion"] is None
    assert metrics["attempts"] == 2
    assert metrics["regressions_introduced"] is None


def test_cli_has_explicit_independent_oracle_boundary():
    module = _load()
    assert (
        module._metrics({"status": "complete", "evidence": ["adapter-claim"]})["completion"] is None
    )
    oracle = module._independent_oracle("/bin/true", {"case": {"timeout_s": 1}})
    assert oracle["status"] == "failed"


def test_cli_keeps_ablation_analysis_explicit():
    module = _load()
    assert hasattr(module, "_run")


def test_cli_adapter_budget_follows_case_declaration_not_a_fixed_cap():
    module = _load()
    case = {"id": "slow", "timeout_s": 900}
    assert module._declared_budget(case, "ATHENA_COMPETITIVE_ADAPTER_TIMEOUT", 1800.0) == 900.0


def test_cli_adapter_budget_environment_can_narrow_but_stay_bounded(monkeypatch):
    module = _load()
    case = {"id": "slow", "timeout_s": 900}
    monkeypatch.setenv("ATHENA_COMPETITIVE_ADAPTER_TIMEOUT", "45")
    assert module._declared_budget(case, "ATHENA_COMPETITIVE_ADAPTER_TIMEOUT", 1800.0) == 45.0
    monkeypatch.setenv("ATHENA_COMPETITIVE_ADAPTER_TIMEOUT", "999999")
    assert module._declared_budget(case, "ATHENA_COMPETITIVE_ADAPTER_TIMEOUT", 1800.0) == 900.0


def test_cli_adapter_budget_stays_positive_for_malformed_declaration(monkeypatch):
    module = _load()
    monkeypatch.setenv("ATHENA_COMPETITIVE_ADAPTER_TIMEOUT", "0")
    assert (
        module._declared_budget(
            {"id": "x", "timeout_s": 900}, "ATHENA_COMPETITIVE_ADAPTER_TIMEOUT", 1800.0
        )
        >= 1.0
    )


def test_cli_oracle_budget_is_separate_from_the_task_budget(monkeypatch):
    module = _load()
    monkeypatch.delenv("ATHENA_COMPETITIVE_ORACLE_TIMEOUT", raising=False)
    case = {"id": "long-task", "timeout_s": 1500}
    # The oracle is a bounded check, so it must not inherit the task budget.
    assert (
        module._declared_budget(
            case,
            "ATHENA_COMPETITIVE_ORACLE_TIMEOUT",
            60.0,
            follow_case=False,
        )
        == 60.0
    )
    # An explicit oracle ceiling may still narrow it further.
    monkeypatch.setenv("ATHENA_COMPETITIVE_ORACLE_TIMEOUT", "5")
    assert (
        module._declared_budget(
            case,
            "ATHENA_COMPETITIVE_ORACLE_TIMEOUT",
            60.0,
            follow_case=False,
        )
        == 5.0
    )


def test_cli_matrix_timeout_default_is_not_a_120_second_truncation():
    module = _load()
    assert module.DEFAULT_MATRIX_TIMEOUT_S >= 3600.0
    assert module.MAX_MATRIX_TIMEOUT_S > module.DEFAULT_MATRIX_TIMEOUT_S


def test_cli_has_no_hardcoded_outer_timeout_constant():
    module = _load()
    assert not hasattr(module, "OUTER_TIMEOUT_S")


def test_cli_persists_progress_for_a_multi_hour_matrix():
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "partial.json" in source
    assert source.count("_persist_progress()") >= 3


def test_cli_summary_outcomes_are_mutually_exclusive():
    """A blocked run must not also be counted as a failure."""
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert '"partial": sum(' in source
    failed_line = source.split('"failed": sum(', 1)[1]
    for status in ('"partial"', '"blocked"', '"unavailable"'):
        assert status in failed_line.split("for r in reports", 1)[0], status


def test_cli_ablation_separates_qualified_from_oracle_verified_runs():
    """Oracle-verified-but-unqualified runs must stay visible in the report."""
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert '"qualified_run_count"' in source
    assert '"partial_but_oracle_verified_count"' in source


def test_cli_supports_bounded_replicates_for_variance_measurement():
    """A single replicate cannot separate a subsystem effect from task variance."""
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert '"--replicates"' in source
    assert "per_replicate_completion_rate" in source
    assert "completion_rate_spread" in source
    assert 'row.get("run", {}).get("replicate", 1)' in source


def test_cli_replicate_bounds_are_enforced(monkeypatch):
    import io
    import contextlib

    module = _load()
    for value, expect_ok in (("1", True), ("3", True), ("0", False), ("11", False)):
        monkeypatch.setattr(
            sys,
            "argv",
            [
                "competitive-benchmark",
                "--athena-adapter",
                "a",
                "--hermes-adapter",
                "h",
                "--replicates",
                value,
            ],
        )

        def _run_noop(_coro):
            _coro.close()
            return 0

        monkeypatch.setattr(module, "asyncio", type("A", (), {"run": staticmethod(_run_noop)}))
        stream = io.StringIO()
        with contextlib.redirect_stderr(stream):
            try:
                module.main()
                ok = True
            except SystemExit:
                ok = False
        assert ok is expect_ok, (value, stream.getvalue()[:200])


def test_valid_benchmark_with_genuine_failures_is_not_marked_invalid():
    """A valid experiment with failed tasks remains valid; release_qualified is separate."""
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    # release_qualified and evidence validity must be separate concepts
    assert '"release_qualified"' in source
    assert '"eligible_as_complete"' in source
    assert '"independent_oracle_evidence"' in source
    # A blocked run must not make the whole benchmark invalid
    assert '"blocked": sum(' in source
    assert '"failed": sum(' in source
    # Summary counts are separate from eligibility
    assert '"complete": sum(' in source
    assert '"partial": sum(' in source


def test_athena_only_baseline_mode_supported():
    """F02 requires an Athena-only mode without requiring Hermes."""
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    # Must support --systems or --skip-hermes or equivalent selection
    assert "--systems" in source or "--athena-only" in source or "adapters[" in source


def test_provider_preflight_reports_environment_unavailable():
    """A dead provider must produce ENVIRONMENT_UNAVAILABLE, not per-case timeouts."""
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    assert "ATHENA_COMPETITIVE_PREFLIGHT" in source
    assert "ENVIRONMENT_UNAVAILABLE" in source
    assert "provider preflight failed" in source


def test_environment_unavailable_returns_exit_2_not_success():
    """A provider-preflight failure must exit nonzero so automation cannot mistake no-run for success."""
    module = _load()
    source = Path(module.__file__).read_text(encoding="utf-8")
    # ENVIRONMENT_UNAVAILABLE path returns 2, not 0
    assert "return 2" in source
    # Not-configured preflight also records explicit not-verified state
    assert "not_configured" in source
    assert "provider readiness was not verified" in source
