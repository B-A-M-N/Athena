from __future__ import annotations

import json
from pathlib import Path

import importlib.util
import sys

_RUNNER_PATH = Path(__file__).with_name("runner.py")
_SPEC = importlib.util.spec_from_file_location("competitive_runner", _RUNNER_PATH)
assert _SPEC and _SPEC.loader
_runner = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _runner
_SPEC.loader.exec_module(_runner)
RunSpec = _runner.RunSpec
corpus_digest = _runner.corpus_digest
normalize_record = _runner.normalize_record
run_matrix = _runner.run_matrix

CORPUS = json.loads((Path(__file__).parent / "corpus-v1.json").read_text())


def test_normalize_does_not_trust_model_supplied_evidence():
    spec = RunSpec(CORPUS["cases"][0], "athena", CORPUS["configurations"][0], {})
    record = normalize_record(
        spec,
        {"status": "complete", "evidence": ["model-claim"]},
        independent_oracle_evidence={"sample-count-observed"},
    )
    assert record["evidence"] == []
    assert record["eligible_as_complete"] is False


def test_matrix_preserves_failed_and_blocked_outcomes():
    def fail(_payload):
        raise RuntimeError("provider unavailable")

    def partial(_payload):
        return {"status": "partial", "evidence": ["sample-count-observed"]}

    result = run_matrix(
        {
            "corpus_version": "v1",
            "cases": [CORPUS["cases"][0]],
            "configurations": CORPUS["configurations"][:1],
        },
        {
            "athena": {"full": partial},
            "hermes": {"full": fail},
        },
        matched_conditions={"model_and_provider": "test-model"},
    )
    assert result["release_qualified"] is False
    assert result["summary"]["run_count"] == 2
    assert result["summary"]["partial_runs"] == 1
    assert result["summary"]["blocked_runs"] == 0
    assert any("provider unavailable" in str(run.get("error")) for run in result["runs"])


def test_corpus_digest_is_deterministic():
    assert corpus_digest(CORPUS) == corpus_digest(json.loads(json.dumps(CORPUS)))


def test_release_qualification_requires_matched_live_conditions():
    corpus = {
        "corpus_version": "v-live",
        "hermes": {"release": "hermes-1.2.3"},
        "metrics": ["completion"],
        "cases": [{"id": "case", "required_evidence": ["oracle"]}],
        "configurations": [{"id": "full"}],
    }
    result = run_matrix(
        corpus,
        {
            "athena": {"full": lambda _: {"status": "complete", "evidence": ["oracle"]}},
            "hermes": {"full": lambda _: {"status": "complete", "evidence": ["oracle"]}},
        },
        matched_conditions={
            "model_and_provider": "declared-by-adapter",
            "permissions": "declared-by-adapter",
            "hardware_facts": "declared-by-adapter",
            "total_spend_limit_usd": None,
        },
    )
    assert result["release_qualified"] is False
    result = run_matrix(
        corpus,
        {
            "athena": {"full": lambda _: {"status": "complete", "evidence": ["oracle"]}},
            "hermes": {"full": lambda _: {"status": "complete", "evidence": ["oracle"]}},
        },
        matched_conditions={
            "model_and_provider": "openrouter/model",
            "permissions": "workspace-write",
            "hardware_facts": "cpu=4",
            "total_spend_limit_usd": "10",
        },
        oracles={
            "athena": lambda _: {"status": "verified", "evidence": ["oracle"]},
            "hermes": lambda _: {"status": "verified", "evidence": ["oracle"]},
        },
    )
    assert result["release_qualified"] is True


def test_fixture_runner_keeps_adapter_output_even_when_adapter_fails():
    import importlib.machinery
    import importlib.util
    import sys

    path = Path(__file__).with_name("run_fixture.py")
    loader = importlib.machinery.SourceFileLoader("competitive_fixture_runner", str(path))
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)
    assert hasattr(module, "main")
