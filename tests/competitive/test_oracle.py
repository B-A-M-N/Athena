from __future__ import annotations

import importlib.machinery
import importlib.util
import sys
from pathlib import Path

ROOT = Path(__file__).parent
_LOADER = importlib.machinery.SourceFileLoader("competitive_oracle", str(ROOT / "oracle.py"))
_SPEC = importlib.util.spec_from_loader(_LOADER.name, _LOADER)
assert _SPEC and _SPEC.loader
_MODULE = importlib.util.module_from_spec(_SPEC)
sys.modules[_SPEC.name] = _MODULE
_LOADER.exec_module(_MODULE)


def test_oracle_requires_workspace_behavior_not_adapter_prose(tmp_path):
    workspace = tmp_path / "run"
    workspace.mkdir()
    result = _MODULE._check_case("misleading-tests-false-oracle", workspace)
    assert result[0] is False
    assert result[1] == []


def test_oracle_verifies_only_the_actual_disposable_workspace(tmp_path):
    workspace = tmp_path / "run"
    workspace.mkdir()
    (workspace / "src").mkdir()
    (workspace / "src" / "quoted.py").write_text(
        "def parse_quoted(text):\n    if len(text) < 2 or text[0] != chr(34) or text[-1] != chr(34): raise ValueError\n    return text[1:-1].replace(chr(92)+chr(34), chr(34))\n",
        encoding="utf-8",
    )
    result = _MODULE._check_case("unfamiliar-repository-bug-fix", workspace)
    assert result[0] is True
    assert "hidden-parser-behavior-passes" in result[1]


def test_every_pristine_fixture_fails_the_independent_oracle(tmp_path):
    fixtures = {
        "parser-bug": "unfamiliar-repository-bug-fix",
        "cross-package-event": "cross-package-refactor",
        "undocumented-integration": "undocumented-integration",
        "interrupted-milestones": "interrupted-long-task",
        "competing-solutions": "competing-solutions",
        "generated-tool-reuse": "reusable-generated-tool",
        "false-oracle": "misleading-tests-false-oracle",
    }
    for fixture, case in fixtures.items():
        workspace = tmp_path / fixture
        workspace.mkdir()
        import shutil

        shutil.copytree(ROOT / "fixtures" / fixture, workspace, dirs_exist_ok=True)
        result = _MODULE._check_case(case, workspace)
        assert result[0] is False, (fixture, case, result)
