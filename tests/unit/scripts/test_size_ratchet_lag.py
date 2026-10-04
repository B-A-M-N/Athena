"""Architecture ratchets must expose existing breadth debt explicitly."""

from __future__ import annotations

import json
import ast
from pathlib import Path


def test_baselines_declare_generic_and_exact_breadth_ratchets():
    payload = json.loads(Path("docs/architecture-size-baseline.json").read_text(encoding="utf-8"))
    assert payload["default-callable-lines"] == 200
    assert payload["default-class-lines"] == 600
    # Named hotspots must carry an exact, current ceiling. Pinning literal
    # line counts here would just re-freeze the debt this ratchet exists to
    # retire; `test_completed_extractions_have_no_committed_headroom` below
    # asserts the exact-value rule that actually matters.
    assert payload["python-class-budgets"]["service/service.py"]["AthenaService"] > 0
    assert payload["python-function-budgets"]["kernel/inference_broker.py"]["_invoke"] > 0


def test_named_budgets_are_not_wider_than_the_object():
    """A named breadth budget must never exceed the object's current size.

    A budget wider than the object is committed headroom: the next change can
    grow the object again without tripping any ratchet. The architecture lint
    already rejects budgets wider than the merge-base baseline, so this test
    covers the same failure mode for the committed file on its own.
    """
    payload = json.loads(Path("docs/architecture-size-baseline.json").read_text(encoding="utf-8"))
    checked = 0
    for family, node_type in (
        ("python-class-budgets", ast.ClassDef),
        ("python-function-budgets", (ast.FunctionDef, ast.AsyncFunctionDef)),
    ):
        for rel, entries in payload[family].items():
            path = Path("src/athena") / rel
            assert path.exists(), f"{rel} is budgeted but the module is gone"
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for name, budget in entries.items():
                nodes = [n for n in ast.walk(tree) if isinstance(n, node_type) and n.name == name]
                assert nodes, f"{rel}::{name} is budgeted but no longer defined"
                # A name defined more than once (e.g. a per-channel `send`)
                # makes a single budget ambiguous -- pin the largest so the
                # ceiling can never be silently matched to a small sibling.
                observed = max(n.end_lineno - n.lineno for n in nodes)
                assert budget <= observed, (
                    f"{rel}::{name} budget {budget} is wider than the object "
                    f"({observed} lines); lower the ratchet"
                )
                checked += 1
    assert checked > 20


def test_high_breadth_objects_are_in_committed_ratchet():
    payload = json.loads(Path("docs/architecture-size-baseline.json").read_text(encoding="utf-8"))
    classes = payload["python-class-budgets"]
    for rel, name in [
        ("affordances/fabric.py", "CapabilityFabric"),
        ("capabilities/dispatcher.py", "CapabilityDispatcher"),
        ("execution/manager.py", "ExecutionManager"),
        ("kernel/inference_broker.py", "InferenceBroker"),
        ("service/service.py", "AthenaService"),
        ("workflows/runs.py", "WorkflowRunStore"),
    ]:
        assert name in classes[rel]


def test_completed_extractions_have_no_committed_headroom():
    """Ratchets for completed seams must move with the extracted boundary."""
    payload = json.loads(Path("docs/architecture-size-baseline.json").read_text(encoding="utf-8"))
    targets = (
        ("reality/gate.py", "RealityGate", "python-class-budgets"),
        ("execution/manager.py", "ExecutionManager", "python-class-budgets"),
        ("service/lifecycle.py", "ServiceLifecycle", "python-class-budgets"),
        ("kernel/inference_broker.py", "_invoke", "python-function-budgets"),
        ("capabilities/synthesis.py", "SynthesisCapability", "python-class-budgets"),
        ("workflows/runs.py", "WorkflowRunStore", "python-class-budgets"),
        ("cli/framebuffer.py", "OIFrameBuffer", "python-class-budgets"),
    )
    for rel, name, family in targets:
        tree = ast.parse((Path("src/athena") / rel).read_text(encoding="utf-8"))
        nodes = (
            node
            for node in ast.walk(tree)
            if (
                isinstance(node, ast.ClassDef)
                if family == "python-class-budgets"
                else isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
            )
            and node.name == name
        )
        node = next(nodes)
        assert payload[family][rel][name] == node.end_lineno - node.lineno


def test_broad_exception_rationales_survive_formatting():
    """Inline rationale comments must stay on the `except` line.

    ``ruff format`` splits a long `except (\n    Exception\n):  # rationale``
    across lines and leaves the comment on the *closing* line, while the
    architecture lint reads the `except` line. The result is a file that looks
    annotated to a human but fails the gate. Rationales are kept within the
    configured line length so both tools agree.
    """
    limit = 100
    offenders = []
    for path in Path("src/athena").rglob("*.py"):
        text = path.read_text(encoding="utf-8")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            continue
        lines = text.splitlines()
        for node in ast.walk(tree):
            if not isinstance(node, ast.ExceptHandler):
                continue
            broad = node.type is None or (
                isinstance(node.type, ast.Name) and node.type.id in {"Exception", "BaseException"}
            )
            if not broad or not (0 < node.lineno <= len(lines)):
                continue
            line = lines[node.lineno - 1]
            if "rationale" not in line.lower() and "broad-exception" not in line.lower():
                # The catch itself was already split across lines; the
                # rationale (if any) sat on a later line the gate cannot see.
                tail = "\n".join(lines[node.lineno - 1 : node.end_lineno])
                if "rationale:" in tail.lower() or "broad-exception:" in tail.lower():
                    offenders.append(f"{path}:{node.lineno} rationale split off the except line")
                continue
            # An over-long `except ...:  # rationale` line is only a problem
            # when the formatter would split the clause. A handler whose type
            # already fits on one line stays put, so length alone is fine.
            fits_on_one_line = "except Exception" in line or "except BaseException" in line
            if len(line) > limit and not fits_on_one_line:
                offenders.append(f"{path}:{node.lineno} ({len(line)} chars)")
    assert not offenders, "rationale comments must fit the line limit: " + ", ".join(offenders)
