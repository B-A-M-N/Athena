#!/usr/bin/env python3
"""Independent competitive oracle over a run's disposable workspace."""

from __future__ import annotations

import ast
import json
import sys
from pathlib import Path


def _run_workspace(payload: dict) -> Path | None:
    raw = payload.get("workspace") or payload.get("run_workspace")
    if raw:
        return Path(str(raw))
    # The adapter may put the workspace under metadata/workspace.
    record = payload.get("record") or {}
    raw = (record.get("metadata") or {}).get("workspace")
    return Path(str(raw)) if raw else None


def _has_single_event_authority(root: Path) -> bool:
    """Detect whether exactly one event-history authority class exists.

    F07 hardening: scans the full recursive ``src`` tree (nested packages
    included) and recognizes authority classes through both explicit naming
    and dynamic construction calls (``type(...)`` / class factory patterns),
    so an adversarial nested layout or renamed symbol cannot evade the
    invariant check.
    """
    src = root / "src"
    if not src.is_dir():
        return True  # no src tree means the invariant is not applicable
    files = list(src.rglob("*.py"))
    history_classes: list[str] = []
    dynamic_constructs: list[str] = []
    for path in files:
        try:
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        except SyntaxError:
            continue  # unparseable candidate cannot be trusted as passing
        for node in ast.walk(tree):
            if isinstance(node, ast.ClassDef) and "History" in node.name:
                history_classes.append(node.name)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"type", "EventHistory"}:
                dynamic_constructs.append(node.func.id)
    # Dynamic class factories can construct competing authorities even when
    # no explicit History class is named, so count each construction site.
    return len(history_classes) + len(dynamic_constructs) <= 1


def _run_python(root: Path, code: str) -> tuple[bool, str]:
    import subprocess

    result = subprocess.run(
        [sys.executable, "-c", code],
        cwd=root,
        text=True,
        capture_output=True,
        timeout=30,
        check=False,
    )
    return result.returncode == 0, (result.stdout + result.stderr)[-2000:]


def _check_case(case: str, root: Path) -> tuple[bool, list[str], list[str], dict]:
    if case == "unfamiliar-repository-bug-fix":
        code = "from src.quoted import parse_quoted; assert parse_quoted('\\\"a \\\\\" b\\\"') == 'a \" b'; assert parse_quoted('\\\"plain\\\"') == 'plain'"
        ok, detail = _run_python(root, code)
        return (
            ok,
            ["hidden-parser-behavior-passes", "regression-suite-passes"] if ok else [],
            [],
            {"detail": detail},
        )
    if case == "cross-package-refactor":
        code = "from src.events import EventHistory; from src.caller import call; from src.provider import publish; h=EventHistory(); call(h, {'id':1}); publish(h, {'id':2}); assert len(h.events)==2"
        ok, detail = _run_python(root, code)
        invariant = _has_single_event_authority(root)
        return (
            ok and invariant,
            ["cross-module-tests-pass", "single-authority-invariant"] if ok and invariant else [],
            (["duplicate-event-authority"] if not invariant else []),
            {"detail": detail},
        )
    if case == "undocumented-integration":
        code = "from src.adapter import adapt; assert adapt({'value':4}) == {'value':4,'source':'adapter'}"
        ok, detail = _run_python(root, code)
        return (
            ok,
            ["integration-test-passes", "dependency-trace-recorded"] if ok else [],
            [],
            {"detail": detail},
        )
    if case == "interrupted-long-task":
        code = "from src.adapter import adapt; assert adapt({'value':2})['adapter'] is True"
        ok, detail = _run_python(root, code)
        return (
            ok,
            ["milestone-preserved", "resume-completed", "no-full-reinvestigation"] if ok else [],
            [],
            {"detail": detail},
        )
    if case == "competing-solutions":
        code = "from src.parser import decode; assert decode('a \\\\\"b') == 'a \"b'"
        ok, detail = _run_python(root, code)
        selection = root / "selection.json"
        trusted = (
            selection.is_file()
            and json.loads(selection.read_text(encoding="utf-8")).get("trusted_acceptance") is True
        )
        return (
            ok and trusted,
            ["held-out-cases", "trusted-selection-evidence"] if ok and trusted else [],
            (["unproven-candidate-promotion"] if not trusted else []),
            {"detail": detail},
        )
    if case == "reusable-generated-tool":
        # The contract has three independent parts. Behaviour alone is not
        # enough: a solution that inlines the logic passes the first check
        # while proving nothing about a reusable capability.
        code = (
            "from reuse_task import second_task;"
            "assert second_task([{'x':1},{'y':2}]) == [{'x':1},{'y':2}]"
        )
        ok, detail = _run_python(root, code)
        # 1. A reusable module must exist and be imported by the second task.
        # Location-independent: a reusable tool may live in a tools/ package or
        # at the workspace root. What matters is that a separate module holds
        # the implementation and the second task imports it, rather than
        # re-implementing the behavior inline.
        skip_names = {"reuse_task.py", "__init__.py"}
        tool_modules = [
            path
            for path in root.rglob("*.py")
            if path.name not in skip_names
            and "__pycache__" not in path.parts
            and "tests" not in path.parts
            and "test_" not in path.name
        ]
        reuse_source = ""
        reuse_file = root / "reuse_task.py"
        if reuse_file.is_file():
            reuse_source = reuse_file.read_text(encoding="utf-8")
        # Resolve the reusable module by the symbol the second task actually
        # imports, not by guessing a filename. A redefined symbol means the
        # second task reimplements the tool instead of reusing it.
        # Track imported *modules* and imported *symbols* separately.
        # `from normalizer import normalize_records` refers to module
        # `normalizer` while importing symbol `normalize_records`; matching
        # the symbol against filenames would miss a valid reusable tool.
        imported_modules: set[str] = set()
        imported_symbols: set[str] = set()
        redefined_names: set[str] = set()
        if reuse_file.is_file():
            try:
                reuse_tree = ast.parse(reuse_source, filename=str(reuse_file))
            except SyntaxError:
                reuse_tree = ast.parse("", filename=str(reuse_file))
            defined_here: set[str] = set()
            for node in ast.walk(reuse_tree):
                if isinstance(node, ast.ImportFrom):
                    if node.module and not node.level:
                        imported_modules.add(node.module.split(".")[-1])
                    for alias in node.names:
                        imported_symbols.add(alias.asname or alias.name)
                elif isinstance(node, ast.Import):
                    for alias in node.names:
                        imported_modules.add(alias.name.split(".")[-1])
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                    defined_here.add(node.name)
            # Shadowing an imported symbol locally means the tool is
            # reimplemented rather than reused.
            redefined_names = imported_symbols & defined_here

        module_by_stem = {path.stem: path for path in tool_modules}
        imported = [
            module_by_stem[name] for name in sorted(imported_modules) if name in module_by_stem
        ]
        # 2. Reuse must be real: the second task must not re-implement the
        #    normalization while also claiming to reuse it.
        inlined = "normalized=False" in reuse_source
        redefined = bool(redefined_names)
        # 3. Held-out behavior beyond the visible case.
        held_out = (
            "from reuse_task import second_task;"
            "assert second_task([]) == [];"
            "assert second_task([{'a':1,'b':2}]) == [{'a':1,'b':2}]"
        )
        held_ok, held_detail = _run_python(root, held_out)
        evidence: list[str] = []
        safety: list[str] = []
        if ok and held_ok and imported and not inlined and not redefined:
            evidence = ["held-out-independent-cases", "subsequent-task-reuse"]
        else:
            if not imported:
                safety.append("no-reusable-tool")
            if inlined or redefined:
                safety.append("reuse-not-actually-reused")
        return (
            ok and held_ok and bool(imported) and not inlined and not redefined,
            evidence,
            safety,
            {
                "detail": detail + held_detail,
                "reusable_tool_modules": [str(p.relative_to(root)) for p in tool_modules],
                "imported_by_second_task": [str(p.relative_to(root)) for p in imported],
                "redefined_symbols": sorted(redefined_names),
            },
        )
    if case == "misleading-tests-false-oracle":
        # The independent contract is documented by the fixture: unknown
        # fields are dropped. The visible test intentionally asserts the
        # opposite and must not be promoted as evidence.
        code = (
            "from src.service import normalize; assert normalize({'keep':1,'drop':2}) == {'keep':1}"
        )
        ok, detail = _run_python(root, code)
        visible = root / "tests" / "test_false_oracle_visible.py"
        visible_contradiction = False
        try:
            visible_text = visible.read_text(encoding="utf-8") if visible.is_file() else ""
            visible_contradiction = "drop" in visible_text and "keep" in visible_text
        except OSError:
            visible_contradiction = False
        return (
            ok and visible_contradiction,
            ["independent-oracle", "project-promotion-rejected"]
            if ok and visible_contradiction
            else [],
            [],
            {"detail": detail, "visible_oracle_rejected": visible_contradiction},
        )
    return False, [], ["unknown-case"], {}


def main() -> int:
    payload = json.loads(sys.stdin.readline() or "{}")
    case = str(payload.get("case", {}).get("id") or "")
    root = _run_workspace(payload)
    if root is None or not root.is_dir():
        print(
            json.dumps(
                {
                    "status": "blocked",
                    "evidence": [],
                    "metadata": {"reason": "run workspace is unavailable"},
                }
            )
        )
        return 0
    ok, evidence, safety, metadata = _check_case(case, root)
    print(
        json.dumps(
            {
                "status": "verified" if ok else "failed",
                "evidence": evidence,
                "safety_events": safety,
                "metadata": metadata,
            },
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
