#!/usr/bin/env python3
"""Run a declared repository fixture through one system adapter."""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
FIXTURE_MODULE_PATH = Path(__file__).with_name("fixtures.py")
_spec = importlib.util.spec_from_file_location("competitive_fixtures_runtime", FIXTURE_MODULE_PATH)
assert _spec and _spec.loader
_module = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = _module
_spec.loader.exec_module(_module)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--adapter", required=True)
    parser.add_argument("--case", required=True)
    parser.add_argument("--configuration", required=True)
    args = parser.parse_args()
    corpus = json.loads(
        (ROOT / "tests" / "competitive" / "corpus-v1.json").read_text(encoding="utf-8")
    )
    case = next((item for item in corpus["cases"] if item["id"] == args.case), None)
    if case is None:
        print(json.dumps({"status": "failed", "metadata": {"reason": "unknown case"}}))
        return 1
    configuration = json.loads(args.configuration)
    # The workspace must be isolated per system. Sharing one directory would let
    # whichever system ran first leave the task already solved for the other,
    # which is not an equivalent-task comparison. The system name comes from
    # the adapter path so both sides get their own pristine fixture copy.
    system = (
        Path(args.adapter)
        .name.replace("-competitive-adapter", "")
        .replace("competitive-adapter", "")
    )
    system = system or "system"
    run_id = os.environ.get("ATHENA_COMPETITIVE_RUN_ID") or os.environ.get("ATHENA_RELEASE_RUN_ID", "")
    parts = [args.case, configuration.get("id", "full"), system]
    if run_id:
        parts.append(run_id)
    workspace = _module.materialize(
        case["setup"]["fixture"],
        Path(os.environ.get("ATHENA_COMPETITIVE_RUN_ROOT", "/tmp/athena-competitive-runs"))
        / "-".join(parts),
    )
    payload = {
        "case": {
            **case,
            "prompt": (
                f"{case['prompt']}\n\nThe starting repository is available at {workspace}. "
                "Inspect the repository with the available file/terminal tools before editing. "
                "Do not ask for an attachment; the repository path above is the attachment."
            ),
        },
        "configuration": configuration,
        "matched_conditions": {},
    }
    adapter_argv = shlex.split(args.adapter)
    if adapter_argv and not Path(adapter_argv[0]).is_absolute():
        candidate = Path(adapter_argv[0])
        if not candidate.exists():
            candidate = ROOT / candidate
        adapter_argv[0] = str(candidate.resolve())
    try:
        result = subprocess.run(
            adapter_argv,
            input=json.dumps(payload) + "\n",
            text=True,
            capture_output=True,
            check=False,
            cwd=workspace,
            env={**os.environ, "ATHENA_COMPETITIVE_WORKSPACE": str(workspace)},
            timeout=min(
                float(case["timeout_s"]),
                float(os.environ.get("ATHENA_COMPETITIVE_TIMEOUT", "1800")),
            ),
        )
    except subprocess.TimeoutExpired:
        print(
            json.dumps(
                {
                    "case_id": case["id"],
                    "status": "blocked",
                    "metrics": {},
                    "metadata": {
                        "reason": "fixture adapter exceeded bounded timeout",
                        "timeout_s": float(os.environ.get("ATHENA_COMPETITIVE_TIMEOUT", "1800")),
                        "workspace": str(workspace),
                    },
                },
                sort_keys=True,
            )
        )
        return 0
    record = {}
    try:
        parsed = json.loads(result.stdout)
        if isinstance(parsed, dict):
            record = parsed
    except (TypeError, ValueError):
        pass
    if result.returncode:
        record["status"] = "blocked" if result.returncode == 124 else "failed"
    record.setdefault("status", "failed" if result.returncode else "blocked")
    record.setdefault("metadata", {})["workspace"] = str(workspace)
    record.setdefault("metadata", {})["stderr"] = result.stderr[-2000:]
    print(json.dumps(record, sort_keys=True))
    return 0 if record["status"] in {"complete", "success", "partial", "blocked"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
