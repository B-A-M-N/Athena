from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).parent
CORPUS = json.loads((ROOT / "corpus-v1.json").read_text(encoding="utf-8"))
_LOADER = importlib.machinery.SourceFileLoader("competitive_fixtures", str(ROOT / "fixtures.py"))
_SPEC = importlib.util.spec_from_loader(_LOADER.name, _LOADER)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_LOADER.exec_module(_MODULE)
materialize = _MODULE.materialize


@pytest.mark.parametrize("case", CORPUS["cases"], ids=lambda case: case["id"])
def test_every_corpus_case_materializes_without_repository_collection(case, tmp_path):
    target = materialize(case["setup"]["fixture"], tmp_path / "workspace")
    assert target.is_dir()
    assert any(target.iterdir())


def test_fixture_copy_is_isolated_from_source(tmp_path):
    source = materialize("parser-bug", tmp_path / "first")
    (source / "new.txt").write_text("run only", encoding="utf-8")
    second = materialize("parser-bug", tmp_path / "second")
    assert not (second / "new.txt").exists()


def test_generated_tool_fixture_does_not_pre_ship_the_reusable_module():
    """A pre-shipped helper makes the generated-tool ablation a no-op."""
    fixture = Path(__file__).parent / "fixtures" / "generated-tool-reuse"
    assert not (fixture / "tools" / "normalize.py").exists()


def test_generated_tool_oracle_requires_real_creation_and_reuse(tmp_path):
    """Behavior alone must not qualify; the tool must exist and be imported."""
    import json
    import subprocess
    import sys

    oracle = Path(__file__).parent / "oracle.py"
    fixture = Path(__file__).parent / "fixtures" / "generated-tool-reuse"

    def run(workspace: Path) -> dict:
        payload = {"case": {"id": "reusable-generated-tool"}, "workspace": str(workspace)}
        out = subprocess.run(
            [sys.executable, str(oracle)],
            input=json.dumps(payload),
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        )
        return json.loads(out.stdout)

    baseline = tmp_path / "baseline"
    subprocess.run(["cp", "-r", str(fixture), str(baseline)], check=True)
    assert run(baseline)["status"] == "failed"

    genuine = tmp_path / "genuine"
    subprocess.run(["cp", "-r", str(fixture), str(genuine)], check=True)
    (genuine / "tools").mkdir()
    (genuine / "tools" / "__init__.py").write_text("", encoding="utf-8")
    (genuine / "tools" / "normalize.py").write_text(
        "def normalize(values):\n    return [dict(value) for value in values]\n",
        encoding="utf-8",
    )
    (genuine / "reuse_task.py").write_text(
        "from tools.normalize import normalize\n\n\n"
        "def second_task(values):\n    return normalize(values)\n",
        encoding="utf-8",
    )
    verified = run(genuine)
    assert verified["status"] == "verified", verified
    assert verified["safety_events"] == []

    # A reusable module at the workspace root must also qualify: the contract
    # is structure (separate module + real import), not a directory name.
    root_level = tmp_path / "root_level"
    subprocess.run(["cp", "-r", str(fixture), str(root_level)], check=True)
    (root_level / "normalizer.py").write_text(
        "def normalize_records(values):\n    return [dict(value) for value in values]\n",
        encoding="utf-8",
    )
    (root_level / "reuse_task.py").write_text(
        "from normalizer import normalize_records\n\n\n"
        "def second_task(values):\n    return normalize_records(values)\n",
        encoding="utf-8",
    )
    assert run(root_level)["status"] == "verified", run(root_level)

    # Re-implementing the tool inside the second task is not real reuse.
    redefined = tmp_path / "redefined"
    subprocess.run(["cp", "-r", str(fixture), str(redefined)], check=True)
    (redefined / "normalizer.py").write_text(
        "def normalize_records(values):\n    return [dict(value) for value in values]\n",
        encoding="utf-8",
    )
    (redefined / "reuse_task.py").write_text(
        "from normalizer import normalize_records\n\n\n"
        "def normalize_records(values):\n"
        "    return [dict(value) for value in values]\n\n\n"
        "def second_task(values):\n    return normalize_records(values)\n",
        encoding="utf-8",
    )
    assert run(redefined)["status"] == "failed"

    inline_only = tmp_path / "inline"
    subprocess.run(["cp", "-r", str(fixture), str(inline_only)], check=True)
    (inline_only / "reuse_task.py").write_text(
        "def second_task(values):\n"
        "    return [dict(value, normalized=False) for value in values]\n",
        encoding="utf-8",
    )
    assert run(inline_only)["status"] == "failed"


def test_materialize_excludes_generated_bytecode_from_fixtures(tmp_path):
    """A stale .pyc must not make a pristine baseline satisfy an oracle."""
    import importlib.machinery
    import importlib.util
    import sys

    loader = importlib.machinery.SourceFileLoader(
        "competitive_fixtures_materialize", str(Path(__file__).parent / "fixtures.py")
    )
    spec = importlib.util.spec_from_loader(loader.name, loader)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    loader.exec_module(module)

    target = tmp_path / "generated-tool-reuse"
    workspace = module.materialize("generated-tool-reuse", target)
    assert not list(workspace.rglob("__pycache__"))
    assert not list(workspace.rglob("*.pyc"))


def test_each_system_gets_an_isolated_workspace(tmp_path, monkeypatch):
    """Sharing one workspace lets the first system solve the task for the second."""
    import subprocess
    import sys

    monkeypatch.setenv("ATHENA_COMPETITIVE_RUN_ROOT", str(tmp_path))
    monkeypatch.setenv("ATHENA_COMPETITIVE_TIMEOUT", "1")

    def workspace_for(adapter: str) -> str:
        out = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).parent / "run_fixture.py"),
                "--adapter",
                adapter,
                "--case",
                "unfamiliar-repository-bug-fix",
                "--configuration",
                '{"id":"full"}',
            ],
            input=json.dumps(
                {"case": {"id": "unfamiliar-repository-bug-fix"}, "configuration": {"id": "full"}}
            ),
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
        )
        return json.loads(out.stdout)["metadata"]["workspace"]

    athena = workspace_for(
        str(Path(__file__).parents[2] / "scripts" / "athena-competitive-adapter")
    )
    hermes = workspace_for(
        str(Path(__file__).parents[2] / "scripts" / "hermes-competitive-adapter")
    )

    assert athena != hermes, "systems must not share a starting repository"
    assert "athena" in athena and "hermes" in hermes


def test_replicates_cannot_share_or_overwrite_oracle_workspaces(tmp_path, monkeypatch):
    """Two replicates that produce different outcomes must retain distinct workspaces."""
    import subprocess
    import sys

    monkeypatch.setenv("ATHENA_COMPETITIVE_RUN_ROOT", str(tmp_path))
    monkeypatch.setenv("ATHENA_COMPETITIVE_TIMEOUT", "1")

    def workspace_for_run_id(run_id: str) -> str:
        out = subprocess.run(
            [
                sys.executable,
                str(Path(__file__).parent / "run_fixture.py"),
                "--adapter",
                str(Path(__file__).parents[2] / "scripts" / "athena-competitive-adapter"),
                "--case",
                "unfamiliar-repository-bug-fix",
                "--configuration",
                '{"id":"full"}',
            ],
            input=json.dumps(
                {"case": {"id": "unfamiliar-repository-bug-fix"}, "configuration": {"id": "full"}}
            ),
            text=True,
            capture_output=True,
            check=True,
            timeout=60,
            env={**os.environ, "ATHENA_COMPETITIVE_RUN_ID": run_id},
        )
        return json.loads(out.stdout)["metadata"]["workspace"]

    ws1 = workspace_for_run_id("benchmark-run-1")
    ws2 = workspace_for_run_id("benchmark-run-2")
    assert ws1 != ws2, "replicates must not share workspaces"
    assert "benchmark-run-1" in ws1 and "benchmark-run-2" in ws2

