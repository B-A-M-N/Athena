"""Choosing a task's isolation floor at admission.

Split out of :mod:`athena.service.task_intake` at a real ownership boundary:
intake owns building the ``TaskSpec``; this module owns the single decision of
how isolated that task must be, and in what order those reasons are consulted.

The order is the contract, and it runs strictest-first:

1. **Offline** autonomy pins ``SPECULATIVE`` regardless of anything the caller
   sent.
2. **Self-host** is a service invariant and wins over copied request metadata,
   including an explicit direct-mode escape hatch.
3. An explicit ``mutation_mode`` -- the operator's deliberate escape -- is
   honoured next.
4. **Coding** autonomy is protected by default. The escape hatch is explicit
   metadata, never a model choice.
5. **Complex coding** work gets a task-local candidate before its first
   mutation. This is deterministic admission authority, not model guidance, and
   the model cannot override it.

An unparseable ``mutation_mode`` is refused rather than defaulted. Defaulting
would silently grant a caller isolation they did not ask for, which is exactly
the failure this ladder exists to prevent.
"""

from __future__ import annotations

from dataclasses import replace

from athena.protocol.tasks import (
    AutonomyLevel,
    MutationMode,
    WorkspaceSpec,
)
from athena.service.work_classification import WorkClass

__all__ = ["resolve_isolation_floor"]


def resolve_isolation_floor(
    workspace: WorkspaceSpec,
    *,
    autonomy: AutonomyLevel,
    raw_mutation_mode: object,
    self_host: bool,
    work_class: WorkClass,
) -> WorkspaceSpec:
    """Return the workspace with the isolation floor admission requires."""
    if autonomy is AutonomyLevel.OFFLINE:
        return replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
    if self_host:
        # The service-enforced self-host boundary wins over any copied request
        # metadata, including an explicit direct-mode escape.
        return replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
    if raw_mutation_mode is not None:
        try:
            mutation_mode = (
                raw_mutation_mode
                if isinstance(raw_mutation_mode, MutationMode)
                else MutationMode(str(raw_mutation_mode))
            )
        except ValueError as exc:
            raise ValueError(
                "mutation_mode must be one of: "
                + ", ".join(mode.value for mode in MutationMode)
            ) from exc
        return replace(workspace, mutation_mode=mutation_mode)
    if autonomy is AutonomyLevel.CODING:
        # Coding tasks are protected by default.  The escape hatch is
        # explicit metadata (mutation_mode=direct), never a model choice.
        return replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
    if work_class is WorkClass.COMPLEX_CODING:
        # Deterministic admission authority: complex coding work gets a
        # task-local candidate before its first mutation. This is not
        # model guidance and is not overridable by the model.
        return replace(workspace, mutation_mode=MutationMode.SPECULATIVE)
    return workspace
