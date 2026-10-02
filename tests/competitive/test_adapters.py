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


def test_athena_adapter_pins_completion_guidance_for_fixture_repairs():
    source = (ROOT / "scripts" / "athena-competitive-adapter").read_text(encoding="utf-8")
    assert "filesystem write operation" in source
    assert "do not invent an expected_sha256" in source
    assert "tests/run_parser_tests.py" in source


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
    assert "task_status" in source
    assert "deadline_exceeded" in source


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
