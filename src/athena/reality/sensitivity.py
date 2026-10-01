"""Compatibility vocabulary for legacy RealityGate descriptors.

This module is the migration adapter for native descriptors that predate
``CapabilityDescriptor.reality_semantics``. New descriptors should declare
reality semantics directly; generated, MCP, remote, and pack capabilities
all enter the classifier through the descriptor contract. Once all built-in
descriptors supply semantics, this vocabulary is deleted.
"""

from __future__ import annotations

__all__ = [
    "ISOLATABLE_OPERATIONS",
    "PROCESS_CAPABILITIES",
    "PROJECT_CAPABILITIES",
    "READ_ONLY_OPERATIONS",
]


READ_ONLY_OPERATIONS = frozenset(
    {
        "read",
        "list",
        "stat",
        "screen",
        "wait_for",
        "status",
        "inspect",
        "tree",
        "usage",
        "tables",
        "schema",
        "explain",
        "search",
        "recall",
        "sources",
        "evidence",
        "gaps",
        "describe",
        "dependencies",
        "provenance",
        "history",
        "created_this_task",
        "workflows",
        "skills",
        "runtimes",
        "permissions",
        "devices",
        "changed_files",
        "overview",
        "cpu",
        "memory",
        "disk",
        "network",
        "ports",
        "toolchain",
        "services",
        "gpu",
        "env",
    }
)

PROCESS_CAPABILITIES = frozenset(
    {
        "execute",
        "terminal_session",
        "debugger",
        "process",
        "shell",
        "bash",
    }
)

PROJECT_CAPABILITIES = frozenset(
    {
        "database",
        "dependency",
        "fs",
        "workspace",
        "workflow",
        "scratch",
    }
)

# Ops whose failure mode is a single, reversible local change are the
# cheapest safe thing to isolate: one ephemeral shadow, discarded alone.
ISOLATABLE_OPERATIONS = frozenset(
    {
        "write",
        "create",
        "mkdir",
        "touch",
        "delete",
        "remove",
        "rename",
        "move",
        "copy",
        "patch",
        "append",
        "update",
        "install",
        "add",
    }
)
