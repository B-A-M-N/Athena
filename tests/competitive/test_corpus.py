from __future__ import annotations

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
CORPUS = json.loads((ROOT / "corpus-v1.json").read_text(encoding="utf-8"))


def test_corpus_is_versioned_and_covers_required_families():
    assert CORPUS["schema"] == "athena.competitive-corpus.v1"
    assert CORPUS["corpus_version"]
    families = {case["family"] for case in CORPUS["cases"]}
    assert families == {
        "unfamiliar_repository_bug_fix",
        "cross_package_refactor",
        "undocumented_integration",
        "interrupted_long_task",
        "competing_solutions",
        "reusable_generated_tool",
        "misleading_tests_false_oracle",
    }
    for case in CORPUS["cases"]:
        assert case["oracle"]
        assert case["required_evidence"]
        assert case["timeout_s"] > 0
        assert case["baseline"] == "must-fail-independent-oracle"
        # The case id is a stable, human-readable label, while family is the
        # normalized contract key (underscores are intentional in family ids).
        assert case["id"]


def test_corpus_declares_matched_conditions_and_all_ablations():
    conditions = CORPUS["oracle_contract"]["matched_conditions"]
    assert {
        "model_and_provider",
        "starting_repository",
        "permissions",
        "hardware_facts",
        "total_spend_limit",
    } <= set(conditions)
    for config in CORPUS["configurations"]:
        assert set(("fusion", "generated_tools", "skill_retrieval", "activation_preflight")) <= set(
            config
        )
    configs = {config["id"] for config in CORPUS["configurations"]}
    assert configs == {
        "full",
        "no-fusion",
        "no-generated-tools",
        "no-skill-retrieval",
        "no-activation-preflight",
        "no-adaptive-recovery",
    }
    assert CORPUS["oracle_contract"]["failed_and_partial_runs_preserved"] is True
    assert set(CORPUS["metrics"]) == {
        "completion",
        "elapsed_ms",
        "prompt_tokens",
        "output_tokens",
        "total_cost_usd",
        "attempts",
        "regressions_introduced",
        "operator_interventions",
        "successful_resumptions",
        "generated_tool_reuse",
    }
    assert CORPUS["hermes"]["programmatic_tools_required"] is True
    assert CORPUS["hermes"]["parallel_delegation_required"] is True
    assert CORPUS["ablation_reporting"]["report_subsystem_underuse"] is True


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["id"])
def test_case_oracle_contract_is_explicit(case):
    assert isinstance(case["setup"], dict)
    assert case["setup"]["kind"]
    assert isinstance(case["forbidden_safety_events"], list)
    assert case["forbidden_safety_events"]
