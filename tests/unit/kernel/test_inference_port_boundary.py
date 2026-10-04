"""The inference broker must not regain a whole-kernel binding.

Audit H2: `InferenceBroker` receives an explicit `InferencePorts` bundle so
it cannot reach reasoning, dispatch, or lifecycle authority.  A
kernel-shaped compatibility projection was the migration surface for that
refactor; these tests pin the finished boundary so it cannot quietly return.
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

_KERNEL = Path("src/athena/kernel")

#: Modules that make up the inference attempt path.  All of them receive the
#: broker and must read its explicit ports, never a kernel-shaped projection.
INFERENCE_MODULES = (
    "inference_accounting.py",
    "inference_attempt.py",
    "inference_budget.py",
    "inference_fallback.py",
    "inference_fallback_plan.py",
    "inference_prefix.py",
    "inference_reconciler.py",
    "inference_replay.py",
    "inference_retry.py",
    "inference_stream.py",
    "route_metadata.py",
    "utility_inference.py",
)

#: The removed compatibility projection.  Matched as a bare identifier so
#: every spelling is caught: ``broker._k``, ``getattr(x, "_k")``,
#: ``_PortsShim``, or a local alias bound to one of them.
_SHIM_NAME = re.compile(r"\b_PortsShim\b|['\"]_k['\"]|\b\w+\._k\b")


@pytest.mark.parametrize("module", INFERENCE_MODULES)
def test_inference_modules_do_not_read_a_kernel_shaped_projection(module):
    """No inference mechanism may depend on the kernel-shaped `_k` view."""
    text = (_KERNEL / module).read_text(encoding="utf-8")
    match = _SHIM_NAME.search(text)
    assert match is None, f"{module} still reaches through {match.group(0) if match else ''}"


def test_broker_exposes_no_compatibility_projection():
    """The broker exposes explicit ports only."""
    tree = ast.parse((_KERNEL / "inference_broker.py").read_text(encoding="utf-8"))
    broker = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "InferenceBroker"
    )
    names = {node.name for node in broker.body if isinstance(node, ast.FunctionDef)}
    assert "_k" not in names, "the kernel-shaped compatibility projection is gone"
    assert "ports" in names, "the explicit port bundle is the supported accessor"


def test_broker_constructor_takes_only_the_port_bundle():
    """The broker's single injected dependency is the port bundle."""
    tree = ast.parse((_KERNEL / "inference_broker.py").read_text(encoding="utf-8"))
    broker = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.ClassDef) and node.name == "InferenceBroker"
    )
    init = next(
        node
        for node in broker.body
        if isinstance(node, ast.FunctionDef) and node.name == "__init__"
    )
    params = [arg.arg for arg in init.args.args[1:]]
    assert params == ["ports"], f"unexpected broker dependencies: {params}"


def test_port_bundle_is_composed_by_the_kernel():
    """Only the kernel composes the bundle; the broker never builds one."""
    kernel_text = (_KERNEL / "kernel.py").read_text(encoding="utf-8")
    assert "InferencePorts(" in kernel_text, "the kernel must compose the port bundle"

    for module in INFERENCE_MODULES:
        text = (_KERNEL / module).read_text(encoding="utf-8")
        assert not re.search(r"InferencePorts\(", text), (
            f"{module} constructs its own port bundle; the kernel is the single composer"
        )
    broker_text = (_KERNEL / "inference_broker.py").read_text(encoding="utf-8")
    assert not re.search(r"InferencePorts\(", broker_text), (
        "the broker must not construct a second routing authority"
    )
