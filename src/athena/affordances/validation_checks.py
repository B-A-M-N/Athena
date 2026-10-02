"""Contract and security checks shared by generated-source validation."""

from __future__ import annotations

from dataclasses import dataclass

import ast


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


def security_checks(tree: ast.AST) -> list[ValidationCheck]:
    """Reject unambiguous host-escape primitives before sandbox execution."""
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
    }
    findings: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
            if node.func.id in forbidden_calls:
                findings.append(f"{node.func.id}()")
        elif isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            is_process_run = (
                node.func.attr == "run"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id in {"os", "subprocess"}
            )
            is_generated_host_call = (
                node.func.attr == "call"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "athena"
            )
            if (node.func.attr in forbidden_calls and not is_generated_host_call) or is_process_run:
                findings.append(f".{node.func.attr}()")
    if findings:
        return [
            ValidationCheck(
                "security",
                "failed",
                "host/process escape primitive is not allowed: " + ", ".join(sorted(set(findings))),
            )
        ]
    return [ValidationCheck("security", "passed")]
