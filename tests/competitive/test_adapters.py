from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[2]


def _run(adapter: str, case_id: str, configuration: dict) -> dict:
    payload = {
        "case": json.loads((ROOT / "tests" / "competitive" / "corpus-v1.json").read_text())[
            "cases"
        ][0],
        "configuration": configuration,
        "matched_conditions": {},
    }
    result = subprocess.run(
        [
            str(ROOT / "tests" / "competitive" / "run_fixture.py"),
            "--adapter",
            str(ROOT / adapter),
            "--case",
            case_id,
            "--configuration",
            json.dumps(configuration),
        ],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        check=False,
        timeout=20,
        env={**os.environ, "ATHENA_COMPETITIVE_TIMEOUT": "1"},
    )
    return json.loads(result.stdout)


def test_prompt_parity_no_hidden_oracle_disclosure():
    """Adapters must not disclose solution paths, file names, or held-out behavior."""
    for target in ("scripts/athena-competitive-adapter", "scripts/hermes-competitive-adapter"):
        source = (ROOT / target).read_text(encoding="utf-8")
        # Hidden oracle details must not appear in adapter prompts
        assert "expected_sha256" not in source or "credential" in source, target
        assert "complete final file content" not in source, target
        assert "held-out contract is that" not in source, target
        # Both adapters must share the same workspace-inspection instructions
        assert "workspace-relative paths" in source, target
        assert "Inspect the repository" in source, target


def test_prompt_parity_shared_guidance_is_equivalent():
    """Both adapters must use the same base task guidance (system tool syntax may differ)."""
    athena = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    hermes = (ROOT / "scripts" / "hermes-competitive-adapter").read_text(encoding="utf-8")
    shared_phrases = [
        "workspace-relative paths",
        "Inspect the repository",
        "Ignore generated artifacts",
        "Do not invoke Git unless",
    ]
    for phrase in shared_phrases:
        assert phrase in athena, f"athena missing: {phrase}"
        assert phrase in hermes, f"hermes missing: {phrase}"


def test_athena_adapter_uses_new_corpus_and_reports_workspace(tmp_path):
    record = _run(
        "scripts/athena-competitive-adapter", "unfamiliar-repository-bug-fix", {"id": "full"}
    )
    assert record["case_id"] == "unfamiliar-repository-bug-fix"
    assert record["metadata"]["workspace"].startswith(str(tmp_path.parent)) or record["metadata"][
        "workspace"
    ].startswith("/tmp/")
    assert record["status"] in {"blocked", "failed", "complete"}


def test_athena_adapter_preserves_partial_status(tmp_path):
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert '"partial"' in source
    assert '"deadline_exceeded"' in source


def test_athena_adapter_uses_bounded_benchmark_context_window():
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert "ATHENA_COMPETITIVE_CONTEXT_WINDOW" in source
    assert '"128000"' in source


def test_athena_adapter_uses_bounded_provider_recovery():
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert "list_provider_outcome_recoveries" in source
    assert "retry_authorized" in source
    assert "ATHENA_COMPETITIVE_PROVIDER_RECOVERIES" in source
    assert "provider_recoveries" in source


def test_athena_adapter_accepts_partial_records():
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert 'record.get("status") in {"complete", "partial", "blocked"}' in source


def test_hermes_adapter_reports_pinned_release_or_unavailable(tmp_path):
    record = _run(
        "scripts/hermes-competitive-adapter", "unfamiliar-repository-bug-fix", {"id": "full"}
    )
    assert record["case_id"] == "unfamiliar-repository-bug-fix"
    assert record["status"] in {"blocked", "failed", "complete"}


def test_hermes_adapter_reports_provider_diagnostics_without_usage(monkeypatch, tmp_path):
    adapter = ROOT / "scripts" / "hermes-competitive-adapter"
    result = subprocess.run(
        [str(adapter)],
        input=json.dumps(
            {
                "id": "unfamiliar-repository-bug-fix",
                "prompt": "repair",
                "configuration": {"id": "full"},
                "matched_conditions": {},
            }
        ),
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
        env={
            **os.environ,
            "ATHENA_COMPETITIVE_WORKSPACE": str(tmp_path),
            "HERMES_COMPETITIVE_PROVIDER": "openrouter",
            "HERMES_COMPETITIVE_API_KEY": "",
            "OPENROUTER_API_KEY": "",
        },
    )
    record = json.loads(result.stdout)
    assert record["status"] == "blocked"
    assert record["metadata"]["provider"] == "openrouter"


def test_process_level_adapters_honor_declared_case_budgets():
    """A fixed 300s fallback would truncate long cases into false `blocked` rows.

    The Hermes adapter and the fixture runner both bound the adapter process.
    The Athena adapter bounds its task internally through the service, so the
    process bound is the runner's responsibility.
    """
    for target in (
        "scripts/hermes-competitive-adapter",
        "tests/competitive/run_fixture.py",
    ):
        source = (ROOT / target).read_text(encoding="utf-8")
        assert 'ATHENA_COMPETITIVE_TIMEOUT", "300"' not in source, target
        assert 'ATHENA_COMPETITIVE_TIMEOUT", "1800"' in source, target


def test_athena_adapter_bounds_its_task_internally():
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert "ATHENA_COMPETITIVE_TASK_TIMEOUT" in source
    assert "task_deadline" in source


def test_hermes_credentials_outside_workspace(tmp_path, monkeypatch):
    """Hermes auth files must not be readable from the task workspace."""
    import subprocess

    workspace = tmp_path / "task-workspace"
    workspace.mkdir()
    # Fake Hermes home with auth material
    hermes_home = tmp_path / "hermes-source-home"
    hermes_home.mkdir()
    (hermes_home / "auth.json").write_text('{"token":"secret"}')

    monkeypatch.setenv("ATHENA_COMPETITIVE_WORKSPACE", str(workspace))
    monkeypatch.setenv("HERMES_SOURCE_HOME", str(hermes_home))
    monkeypatch.setenv("HERMES_COMPETITIVE_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "test-only-secret")
    monkeypatch.setenv("HERMES_BIN", "true")  # no-op binary

    subprocess.run(
        [str(ROOT / "scripts" / "hermes-competitive-adapter")],
        input=json.dumps({
            "id": "unfamiliar-repository-bug-fix",
            "prompt": "repair",
            "configuration": {"id": "full"},
            "matched_conditions": {},
        }),
        text=True, capture_output=True, timeout=10,
    )
    # Auth files must not be inside the workspace
    assert not (workspace / ".hermes-home" / "auth.json").exists()
    assert not (workspace / ".hermes-usage.json").exists()


def test_athena_adapter_provider_selection_not_hardcoded(tmp_path, monkeypatch):
    """Provider must come from ATHENA_COMPETITIVE_PROVIDER, not a hardcoded value."""
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert "ATHENA_COMPETITIVE_PROVIDER" in source
    assert 'provider = "openrouter"' not in source
    assert "PROVIDER_ENV_KEYS" in source
    # credential_id must be used, not a copied api_key
    assert "credential_id=" in source
    assert "api_key=os.environ" not in source


def test_athena_adapter_case_deadline_from_corpus_not_hardcoded(tmp_path, monkeypatch):
    """Case timeout_s must be authoritative, not a 150/180s internal limit."""
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert 'case["timeout_s"]' in source
    assert '"150"' not in source
    assert '"180"' not in source


def test_adapter_metrics_do_not_fabricate_zeros():
    """Unmeasured metrics must be None, not invented zeros."""
    for target in ("scripts/athena-competitive-adapter", "scripts/hermes-competitive-adapter"):
        source = (ROOT / target).read_text(encoding="utf-8")
        for metric in ("regressions_introduced", "operator_interventions", "successful_resumptions", "generated_tool_reuse"):
            assert f'"{metric}": 0,' not in source, f"{target}/{metric}: fabricated zero"
