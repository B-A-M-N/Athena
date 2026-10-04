"""Self-host admission constraints applied at task intake.

Split out of :mod:`athena.service.task_intake` at a real ownership boundary:
intake owns building the canonical ``TaskSpec``; this module owns the
constraints that a self-host task must satisfy before one can be built at all.

Self-hosting is a **service invariant, not a CLI convention.** A caller cannot
escape the candidate/review boundary by sending a direct mutation mode or a
permissive network workspace, which is why every field below is overwritten
rather than honoured:

* autonomy is forced to ``CODING``;
* the workspace is forced to ``DENY`` network and ``SPECULATIVE`` mutation, so
  a self-hosted task cannot reach the network or touch state unreviewed;
* the review-before-commit marker is always set.

The required gates are checked, not defaulted. A self-host task without a
trusted verification environment or without service-owned gate criteria is
refused rather than admitted with a weaker proof contract -- and the gates are
written into ``acceptance_criteria`` rather than left in private metadata,
because the verifier's acceptance evaluator has to be able to enforce them.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Mapping

from athena.protocol.tasks import (
    AutonomyLevel,
    MutationMode,
    NetworkPolicy,
    WorkspaceSpec,
)

__all__ = ["apply_self_host_constraints"]


def apply_self_host_constraints(
    *,
    meta: dict[str, Any],
    workspace: WorkspaceSpec,
    trusted_verification: Any,
    trusted_gate_criteria: tuple[str, ...],
    trusted_gate_bundle: Mapping[str, Any] | None = None,
    trusted_mission_plan: Mapping[str, Any] | None = None,
) -> WorkspaceSpec:
    """Force the self-host safety envelope onto metadata and workspace."""
    meta["autonomy"] = AutonomyLevel.CODING.value
    meta["_athena_self_host"] = True
    meta["_athena_review_before_commit"] = True
    if trusted_verification is None:
        raise ValueError("self-host tasks require a trusted verification environment")
    if not trusted_gate_criteria:
        raise ValueError("self-host tasks require service-owned verification gates")
    meta["_athena_verification_environment"] = trusted_verification.to_record()
    meta["_athena_required_gates"] = list(trusted_gate_criteria)
    # The trusted criteria are the task's actual proof contract.  Do not leave
    # them only in private metadata where the verifier's acceptance evaluator
    # cannot enforce them.
    meta["acceptance_criteria"] = list(trusted_gate_criteria)
    if trusted_gate_bundle is not None:
        meta["_athena_gate_bundle"] = dict(trusted_gate_bundle)
    if trusted_mission_plan is not None:
        meta["_athena_mission_plan"] = dict(trusted_mission_plan)
    return replace(
        workspace,
        network_policy=NetworkPolicy.DENY,
        mutation_mode=MutationMode.SPECULATIVE,
    )
