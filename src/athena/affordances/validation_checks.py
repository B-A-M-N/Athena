"""Contract and security checks shared by generated-source validation."""

from __future__ import annotations

from dataclasses import dataclass

import ast
from collections.abc import Mapping


@dataclass(frozen=True)
class ValidationCheck:
    name: str
    status: str  # passed | failed | skipped | timed_out | unavailable | tool_error
    detail: str = ""
    tool: str | None = None

    def to_dict(self) -> dict[str, str]:
        value = {"name": self.name, "status": self.status, "detail": self.detail}
        if self.tool:
            value["tool"] = self.tool
        return value


__all__ = ["ValidationCheck", "contract_checks", "security_checks"]


def contract_checks(tree: ast.AST) -> list[ValidationCheck]:
    if not isinstance(tree, ast.Module):
        return [ValidationCheck("interface", "failed", "source must be a module")]
    definitions = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "run"
    ]
    if len(definitions) != 1:
        return [
            ValidationCheck(
                "interface", "failed", "source must define exactly one run(args) function"
            )
        ]
    function = definitions[0]
    if isinstance(function, ast.AsyncFunctionDef):
        return [ValidationCheck("interface", "failed", "run must be a synchronous function")]
    if len(function.args.posonlyargs) + len(function.args.args) != 1:
        return [
            ValidationCheck("interface", "failed", "run must accept exactly one args parameter")
        ]
    return [ValidationCheck("interface", "passed")]


_FORBIDDEN_ROOT_MODULES = frozenset(
    {"subprocess", "multiprocessing", "concurrent", "ctypes", "os", "asyncio"}
)
_FORBIDDEN_ATTRIBUTES = frozenset(
    {
        "system",
        "popen",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "fork",
        "posix_spawn",
        "spawn",
        "spawnl",
        "spawnle",
        "spawnv",
        "spawnve",
        "run",
        "run_coroutine_process",
        "create_subprocess_exec",
        "create_subprocess_shell",
        "CDLL",
        "CDLL_NONE",
        "CDLL_PRIVATE",
        "CDLL_PUBLIC",
        "PyDLL",
        "Process",
    }
)

# os and asyncio are common in generated code for safe operations, so
# only their process/host-escape attributes are forbidden. The root module
# must still appear for these to be caught by the same root+attr check.
_OS_FORBIDDEN_ATTRIBUTES = frozenset({"fork", "posix_spawn", "system", "popen"})
_ASYNCIO_FORBIDDEN_ATTRIBUTES = frozenset(
    {"create_subprocess_exec", "create_subprocess_shell"}
)


def _qualified_name(node: ast.AST) -> tuple[str, ...] | None:
    """Resolve simple imported aliases without executing source."""
    names: list[str] = []
    current = node
    while isinstance(current, ast.Attribute):
        names.append(current.attr)
        current = current.value
    if isinstance(current, ast.Name):
        names.append(current.id)
        return tuple(reversed(names))
    return None


def security_checks(tree: ast.AST, *, aliases: Mapping[str, str] | None = None) -> list[ValidationCheck]:
    """Reject direct process/host-escape APIs regardless of local aliasing.

    This is preflight defense in depth, not the containment authority. A
    syntax variation must never expand runtime authority; the execution-owned
    spawn boundary remains the actual enforcement point.
    """
    imports: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for item in node.names:
                imports[item.asname or item.name.split(".", 1)[0]] = item.name
        elif isinstance(node, ast.ImportFrom):
            if node.module and node.names:
                for item in node.names:
                    imports[item.asname or item.name] = node.module
    # Track variable assignments that alias a known module name
    # (``sub = subprocess``), so an indirect binding cannot bypass the
    # forbidden-module check. The ``aliases`` parameter supplies
    # caller-known bindings for callers that have already resolved them.
    if aliases:
        imports.update({str(k): str(v) for k, v in aliases.items()})
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Name):
            bound = node.value.id
            if bound in imports:
                for target in node.targets:
                    if isinstance(target, ast.Name):
                        imports[target.id] = imports[bound]
    forbidden_calls = {
        "eval",
        "exec",
        "compile",
        "__import__",
        "system",
        "popen",
        "Popen",
        "call",
        "check_call",
        "check_output",
        "CDLL",
        "fork",
        "posix_spawn",
        "create_subprocess_exec",
        "create_subprocess_shell",
        "Process",
    }
    findings: list[str] = []

    def root_module(name: str) -> str:
        return imports.get(name, name).split(".", 1)[0]

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name):
                if node.func.id in forbidden_calls:
                    findings.append(f"{node.func.id}()")
                continue
            if not isinstance(node.func, ast.Attribute):
                continue
            is_generated_host_call = (
                node.func.attr == "call"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "athena"
            )
            if is_generated_host_call:
                continue
            qualified = _qualified_name(node.func.value)
            if not qualified:
                if node.func.attr in forbidden_calls:
                    findings.append(f".{node.func.attr}()")
                continue
            root = root_module(qualified[0])
            if root in _FORBIDDEN_ROOT_MODULES and (
                node.func.attr in _FORBIDDEN_ATTRIBUTES or qualified[-1] in forbidden_calls
            ):
                findings.append(".".join((*qualified, node.func.attr)))
            elif root == "os" and node.func.attr in _OS_FORBIDDEN_ATTRIBUTES:
                findings.append(".".join((*qualified, node.func.attr)))
            elif root == "asyncio" and node.func.attr in _ASYNCIO_FORBIDDEN_ATTRIBUTES:
                findings.append(".".join((*qualified, node.func.attr)))
    if findings:
        return [
            ValidationCheck(
                "security",
                "failed",
                "host/process escape primitive is not allowed: " + ", ".join(sorted(set(findings))),
            )
        ]
    return [ValidationCheck("security", "passed")]
