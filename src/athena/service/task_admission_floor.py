"""Admitted mutation-floor resolution for task normalization.

Extracted from :mod:`athena.service.task_intake` at the floor boundary: the
intake module assembles the full spec; this module owns the single rule that
determines whether a task enters under DIRECT or SPECULATIVE enforcement.
"""

from __future__ import annotations

from athena.protocol.tasks import MutationMode
from athena.protocol.work_classification import WorkClass


def admitted_mutation_mode(
    work_class: WorkClass,
    workspace_mutation_mode: MutationMode | None,
) -> MutationMode:
    """Return the mutation mode the task will actually be admitted under.

    A complex-coding task entering with DIRECT is narrowed to SPECULATIVE;
    both the workspace and the plan must agree or the plan is weaker than
    the runtime enforcement the workspace will actually apply.
    """
    if (
        work_class is WorkClass.COMPLEX_CODING
        and workspace_mutation_mode is MutationMode.DIRECT
    ):
        return MutationMode.SPECULATIVE
    return workspace_mutation_mode if workspace_mutation_mode is not None else MutationMode.DIRECT
