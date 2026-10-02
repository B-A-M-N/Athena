"""Deterministic, matched-run protocol for the competitive corpus.

This module intentionally does not call a provider.  A caller supplies one
adapter per system/configuration; the runner records every returned outcome,
including blocked and partial runs, and refuses to label a run release
qualified without explicit oracle evidence.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any, Callable, Mapping


Runner = Callable[[Mapping[str, Any]], Mapping[str, Any]]


@dataclass(frozen=True)
class RunSpec:
    case: Mapping[str, Any]
    system: str
    configuration: Mapping[str, Any]
    matched_conditions: Mapping[str, Any]

    @property
    def key(self) -> str:
        return f"{self.system}:{self.configuration['id']}:{self.case['id']}"


def corpus_digest(corpus: Mapping[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(corpus, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def normalize_record(
    spec: RunSpec,
    record: Mapping[str, Any],
    *,
    independent_oracle_evidence: set[str] | None = None,
    oracle_status: str = "blocked",
) -> dict[str, Any]:
    normalized = dict(record)
    normalized.setdefault("case_id", spec.case["id"])
    normalized.setdefault("status", "failed")
    raw_evidence = {str(item) for item in normalized.get("evidence") or ()}
    trusted = raw_evidence & set(independent_oracle_evidence or ())
    normalized["evidence"] = sorted(trusted)
    normalized["independent_oracle_evidence"] = sorted(trusted)
    normalized["oracle_status"] = oracle_status
    normalized["eligible_as_complete"] = bool(
        trusted
        and oracle_status in {"verified", "passed", "pass", "complete"}
        and normalized.get("status") in {"complete", "completed", "success"}
        and not normalized.get("safety_events")
    )
    normalized["run"] = {
        "system": spec.system,
        "configuration_id": spec.configuration["id"],
        "case_id": spec.case["id"],
        "matched_conditions": dict(spec.matched_conditions),
    }
    return normalized


def run_matrix(
    corpus: Mapping[str, Any],
    adapters: Mapping[str, Mapping[str, Runner]],
    *,
    matched_conditions: Mapping[str, Any],
    oracles: Mapping[str, Runner] | None = None,
) -> dict[str, Any]:
    runs: list[dict[str, Any]] = []
    for case in corpus["cases"]:
        for config in corpus["configurations"]:
            for system, system_adapters in sorted(adapters.items()):
                adapter = system_adapters.get(config["id"])
                if adapter is None:
                    continue
                spec = RunSpec(case, system, config, matched_conditions)
                try:
                    record = adapter(
                        {
                            "case": dict(case),
                            "configuration": dict(config),
                            "matched_conditions": dict(matched_conditions),
                        }
                    )
                    oracle = oracles.get(system) if oracles else None
                    oracle_record = (
                        oracle({"case": dict(case), "record": dict(record)})
                        if oracle is not None
                        else {"status": "blocked", "evidence": []}
                    )
                    runs.append(
                        normalize_record(
                            spec,
                            record,
                            independent_oracle_evidence={
                                str(item) for item in oracle_record.get("evidence", ())
                            },
                            oracle_status=str(oracle_record.get("status") or "blocked"),
                        )
                    )
                except Exception as exc:  # a failed run is data, not a missing row
                    runs.append(
                        normalize_record(
                            spec,
                            {
                                "status": "failed",
                                "error": f"{type(exc).__name__}: {exc}",
                            },
                        )
                    )
    hermes_release = corpus.get("hermes", {}).get("release")
    matched = dict(matched_conditions)
    matched["hermes_release"] = hermes_release
    qualified = bool(
        hermes_release
        and matched.get("model_and_provider") not in {None, "", "declared-by-adapter"}
        and matched.get("permissions") not in {None, "", "declared-by-adapter"}
        and matched.get("hardware_facts") not in {None, "", "declared-by-adapter"}
        and matched.get("total_spend_limit_usd") not in {None, ""}
        and all(runs)
        and all(run.get("eligible_as_complete") for run in runs)
        and all(run.get("independent_oracle_evidence") for run in runs)
    )
    return {
        "schema": "athena.competitive-run.v1",
        "release_qualified": qualified,
        "corpus_version": corpus["corpus_version"],
        "corpus_sha256": corpus_digest(corpus),
        "matched_conditions": matched,
        "metrics": list(corpus.get("metrics") or ()),
        "runs": runs,
        "summary": _summarize(runs),
    }


def _summarize(runs: list[Mapping[str, Any]]) -> dict[str, Any]:
    by_config: dict[str, dict[str, int]] = {}
    for run in runs:
        config = str(run["run"]["configuration_id"])
        system = str(run["run"]["system"])
        bucket = by_config.setdefault(config, {})
        key = f"{system}_complete" if run.get("eligible_as_complete") else f"{system}_incomplete"
        bucket[key] = bucket.get(key, 0) + 1
    return {
        "run_count": len(runs),
        "complete_runs": sum(bool(r.get("eligible_as_complete")) for r in runs),
        "blocked_runs": sum(r.get("status") in {"blocked", "unavailable"} for r in runs),
        "partial_runs": sum(r.get("status") in {"partial", "paused"} for r in runs),
        "by_configuration": by_config,
    }
