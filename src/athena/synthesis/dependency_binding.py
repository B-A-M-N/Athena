"""Binding declared dependencies to a concrete generated runtime environment.

Split out of :class:`~athena.synthesis.engine.SynthesisEngine` at a real
ownership boundary: the engine owns candidate lifecycle; this module resolves
declared requirements against the workspace that will actually run them.

The contract: **dependencies require a workspace context.** A generated
capability that declares a dependency but has no workspace to resolve it
against is refused rather than run with a partially-satisfied environment,
because a missing import path would otherwise surface as an opaque runtime
failure inside the sandbox.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

__all__ = ["dependency_metadata", "dependency_paths"]

_MISSING_WORKSPACE = "generated capability dependencies require a workspace context"


def dependency_paths(
    requirements: Sequence[Any],
    workspace_root: str | None,
    *,
    expected_fingerprint: str | None = None,
) -> tuple[str, ...]:
    """Resolve declared requirements into the runtime's import paths."""
    if not requirements:
        return ()
    if not workspace_root:
        raise ValueError(_MISSING_WORKSPACE)
    from athena.execution.dependencies import resolve_dependency_environment

    environment = resolve_dependency_environment(
        workspace_root, requirements, expected_fingerprint=expected_fingerprint
    )
    return environment.python_path


def dependency_metadata(
    requirements: Sequence[Any],
    workspace_root: str | None,
) -> dict:
    """Describe the resolved environment for durable provenance."""
    if not requirements:
        return {}
    if not workspace_root:
        raise ValueError(_MISSING_WORKSPACE)
    from athena.execution.dependencies import resolve_dependency_environment

    environment = resolve_dependency_environment(workspace_root, requirements)
    return environment.to_metadata()
