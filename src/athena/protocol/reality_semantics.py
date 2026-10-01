"""Descriptor-owned reality semantics (audit item 3).

Replaces hard-coded capability-name vocabulary in Reality: a descriptor
can declare "this operation writes one declared filesystem resource and
is reversible" or "this operation invokes opaque code" without Reality
knowing capability names. All fields default to conservative values; when
absent, Reality falls back to its compatibility vocabulary.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

__all__ = ["RealitySemantics"]


@dataclass(frozen=True)
class RealitySemantics:
    """Reality-relevant semantics declared by the capability descriptor."""

    # The call is bound to the task/project workspace and its mutations
    # are visible to the workspace revision tracker.
    workspace_binding: str = "unknown"  # "project" | "process" | "unbound" | "unknown"
    # The operation can execute arbitrary code whose writes are not fully
    # expressed by the declared effects (shell, python, PTY, generated code).
    opaque_execution: bool = False
    # The operation's effect is a single reversible local change.
    reversible: bool = False
    # The operation mutates the environment beyond the workspace
    # (network writes, external messages, privileged actions).
    environment_mutation: bool = False
    # Minimum verification tier required before the effect enters reality.
    verification_floor: str = "deferred-to-completion"
    # Optional per-operation override resolver. Receives the concrete
    # arguments and returns a RealitySemantics for that operation.
    operation_resolver: Any = None

    def resolve(self, arguments: dict) -> "RealitySemantics":
        """Return the semantics for a concrete call."""
        if self.operation_resolver is not None:
            resolved = self.operation_resolver(arguments)
            if isinstance(resolved, RealitySemantics):
                return resolved
        return self
