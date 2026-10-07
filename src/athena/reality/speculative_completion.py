"""Speculative completion: verify and promote one durable task-local candidate.

Split out of :class:`~athena.reality.coordinator.RealityCoordinator` at a
real ownership boundary: the coordinator owns reality authority; this module
owns the sequence that turns a verified shadow branch into a real commit.

The invariant that makes this safe, and the reason it is not simply "verify
then commit":

**a mutation objective must have an actual candidate diff.** Passing tests on
an unchanged clone are not proof that the requested work happened. Admitting
that state would let a malformed write batch produce a false COMPLETE and an
empty commit, so a mutation objective with no changed resources is
deactivated, discarded, and returned PARTIAL with an unresolved reason.

The policy profile is also bound *before* verification is recorded, so the
certificate and the later commit share one policy identity.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from athena.concurrency.autonomy import resolve_autonomy_value
from athena.protocol.events import EV
from athena.protocol.tasks import TaskStatus
from athena.protocol.termination import TerminationDecision
from athena.reality.completion_result import RealityCompletionResult
from athena.reality.verified_completion_replay import replay_verified_completion
from athena.strategy import MUTATION, resolve_turn_intent
from athena.reality.candidate_impact import candidate_impact
from athena.reality.verification_events import (
    emit_verification_results,
    emit_verification_started,
)

__all__ = [
    "commit_speculative_completion",
    "prepare_speculative_completion",
    "prepare_speculative_completion_proof",
]

_logger = logging.getLogger("athena.reality")


async def prepare_speculative_completion(
    coordinator: Any,
    task: Any,
    decision: Any,
    branch: Any,
) -> RealityCompletionResult:
    """Prove, reconcile, and only then promote one durable task-local candidate."""
    completion = await prepare_speculative_completion_proof(
        coordinator, task, decision, branch
    )
    if completion.prepared_branch_id is None:
        return completion
    return await commit_speculative_completion(
        coordinator,
        task,
        completion.decision,
        branch,
        prepared_branch_id=completion.prepared_branch_id,
    )


async def prepare_speculative_completion_proof(
    coordinator: Any,
    task: Any,
    decision: Any,
    branch: Any,
) -> RealityCompletionResult:
    """Verify one durable task-local candidate without mutating reality."""
    changed_resources, impact = await candidate_impact(coordinator, branch)

    # A mutation objective must have an actual candidate diff. Passing
    # tests on an unchanged clone are not proof that requested work was
    # performed; admitting that state would let a malformed write batch
    # produce a false COMPLETE and an empty commit.
    if resolve_turn_intent(task.objective).kind == MUTATION and not changed_resources:
        await coordinator._gate.deactivate_branch(task.id)
        await coordinator._discard_branch(
            branch,
            reason="mutation objective produced no candidate changes",
        )
        return RealityCompletionResult(
            decision=TerminationDecision(
                terminal=True,
                status=TaskStatus.PARTIAL,
                reason="mutation objective produced no candidate changes",
                unresolved=("mutation_changes",),
            ),
            branch_id=branch.id,
        )

    criteria = await coordinator._criteria_for(
        task,
        workspace=branch.shadow_workspace,
        changed_resources=changed_resources,
        impact=impact,
        profile_workspace=branch.base_workspace,
    )

    # Detach the branch from the gate's routing map up front.  This lets
    # verification dispatch directly against the shadow workspace (DIRECT)
    # without the gate rejecting the workspace mismatch, and ensures the
    # subsequent commit routes to the real base workspace.
    await coordinator._gate.deactivate_branch(task.id)

    # The policy profile is part of the environment proof. Bind it before
    # recording verification so the certificate and the later commit use
    # exactly the same policy identity.
    if branch.policy_profile is None and task.metadata:
        branch.policy_profile = resolve_autonomy_value(task.metadata.get("autonomy"))

    await emit_verification_started(coordinator, task, branch, criteria)
    results = await coordinator._verify_or_fail(task, criteria, branch.shadow_workspace)
    await emit_verification_results(coordinator, task, branch, results)
    await coordinator._shadow.record_verification(
        branch,
        results,
        verification_plan=coordinator._candidate_verification.plan_for(task.id),
        proof_authority=(task.metadata or {}).get("_athena_gate_bundle"),
    )

    # Reliability telemetry (review item 31).
    await coordinator._candidate_verification.record_reliability(
        task.id,
        event_sink=coordinator._event_sink,
        phase="candidate_verification",
        branch_id=branch.id,
        criteria_count=len(criteria),
        passed_count=sum(1 for r in results if r.get("passed")),
        failed_count=sum(1 for r in results if not r.get("passed")),
        required_strength=(
            (coordinator._candidate_verification.plan_for(task.id) or {}).get("required_strength")
            or "standard"
        ),
        work_class=(task.metadata or {}).get("_athena_work_class"),
    )

    if branch.status == "VERIFIED":
        coordinator._mark_runtime_late_escalation(task.id)

    if branch.status != "VERIFIED":
        # Known unsupported resource types are rejected before commit and
        # remain retained for an explicit future implementation/discard.
        if not branch.unsupported_resources:
            await coordinator._discard_branch(
                branch, reason="candidate did not satisfy acceptance criteria"
            )
        return RealityCompletionResult(
            decision=TerminationDecision(
                terminal=True,
                status=TaskStatus.PARTIAL,
                reason=branch.error or "candidate cannot be represented safely",
            ),
            branch_id=branch.id,
        )

    unresolved: list[str] = [str(r["id"]) for r in results if not r.get("passed")]
    if unresolved:
        await coordinator._discard_branch(
            branch, reason="candidate did not satisfy acceptance criteria"
        )
        return RealityCompletionResult(
            decision=TerminationDecision(
                terminal=True,
                status=TaskStatus.PARTIAL,
                reason="acceptance criteria not satisfied against candidate",
                unresolved=tuple(unresolved),
            ),
            branch_id=branch.id,
        )

    # The work graph is a completion authority, not a post-promotion auditor.
    # Reconcile before persistence and before any Reality promotion so Reality
    # can never become more committed than the terminal decision permits.
    if decision.status is TaskStatus.COMPLETE:
        from athena.kernel.work_graph_completion import reconcile_work_graph_on_complete

        reconciliation = await reconcile_work_graph_on_complete(
            task, decision, decision.status
        )
        if not reconciliation.is_complete:
            merged_unresolved = tuple(dict.fromkeys(
                (*(decision.unresolved or ()), *reconciliation.unresolved_milestones)
            ))
            await coordinator._discard_branch(
                branch,
                reason="work graph rejected complete",
            )
            return RealityCompletionResult(
                decision=replace(
                    decision,
                    status=reconciliation.status,
                    reason=reconciliation.reason or decision.reason,
                    unresolved=merged_unresolved,
                ),
                branch_id=branch.id,
                reconciliation=reconciliation,
            )

    if bool((task.metadata or {}).get("_athena_review_before_commit")):
        # Verification is complete, but self-hosted work has an explicit
        # human gate. Reattach the verified branch so Git/execute and the
        # restart path continue to resolve the candidate workspace.
        activate = getattr(coordinator._gate, "activate_branch", None)
        if callable(activate):
            activate(branch)
        certificate = branch.verification_certificate
        await coordinator._emit(
            EV["CANDIDATE_READY_FOR_REVIEW"],
            {
                "branch_id": branch.id,
                "base_fingerprint": certificate.get("base_fingerprint"),
                "candidate_fingerprint": certificate.get("candidate_fingerprint"),
                "certificate_hash": certificate.get("certificate_hash"),
                "changed_resources": list(certificate.get("changed_resources") or []),
            },
            task,
        )
        return RealityCompletionResult(
            decision=decision,
            branch_id=branch.id,
            certificate=certificate.to_record()
            if hasattr(certificate, "to_record")
            else dict(certificate),
        )

    coordinator._completion.begin_verified(
        task_id=task.id,
        branch_id=branch.id,
        decision=decision,
        certificate=branch.verification_certificate,
    )
    return RealityCompletionResult(
        decision=decision,
        branch_id=branch.id,
        prepared_branch_id=branch.id,
        certificate=(
            branch.verification_certificate.to_record()
            if hasattr(branch.verification_certificate, "to_record")
            else dict(branch.verification_certificate or {})
        ),
    )


async def commit_speculative_completion(
    coordinator: Any,
    task: Any,
    decision: Any,
    branch: Any,
    *,
    prepared_branch_id: str,
) -> RealityCompletionResult:
    """Promote exactly one prepared proof after its terminal authority accepts it."""
    if branch.id != prepared_branch_id:
        return RealityCompletionResult(
            decision=TerminationDecision(
                terminal=True,
                status=TaskStatus.RECOVERY_REQUIRED,
                reason="prepared Reality proof identity does not match the selected candidate",
            ),
            branch_id=branch.id,
            prepared_branch_id=prepared_branch_id,
        )
    certificate = branch.verification_certificate
    candidate_revision = replay_verified_completion(
        coordinator._shadow._manifest(branch.shadow_workspace.root)
    )
    base_revision = replay_verified_completion(branch.base_manifest)
    if (
        not getattr(certificate, "valid", lambda: False)()
        or str(certificate.get("branch_id") or "") != branch.id
        or str(certificate.get("task_id") or "") != task.id
        or str(certificate.get("base_revision") or "") != base_revision
        or str(certificate.get("candidate_revision") or "") != candidate_revision
    ):
        return RealityCompletionResult(
            decision=TerminationDecision(
                terminal=True,
                status=TaskStatus.RECOVERY_REQUIRED,
                reason="prepared Reality proof identity is stale or invalid",
            ),
            branch_id=branch.id,
            prepared_branch_id=prepared_branch_id,
        )

    # Begin/reuse the journal only after both terminal authorities accept
    # the same proof identity and before the uncertain promotion boundary.
    coordinator._completion.begin_verified(
        task_id=task.id,
        branch_id=branch.id,
        decision=decision,
        certificate=certificate,
    )

    commit = await coordinator._shadow.commit(branch, defer_cleanup=True)
    if commit.get("status") == "committed":
        coordinator._completion.mark_commit_proven(
            task.id,
            final_fingerprint=commit.get("final_fingerprint"),
        )
        return RealityCompletionResult(
            decision=decision,
            committed=True,
            branch_id=branch.id,
            certificate=branch.verification_certificate or None,
        )

    error = commit.get("error") or "candidate commit failed"
    status = {
        "CONFLICT": TaskStatus.RECOVERY_REQUIRED,
        "RECOVERY_REQUIRED": TaskStatus.RECOVERY_REQUIRED,
        "STALE_CERTIFICATE": TaskStatus.RECOVERY_REQUIRED,
        "FAILED": TaskStatus.PARTIAL,
    }.get(str(commit.get("status")), TaskStatus.PARTIAL)
    if status is TaskStatus.PARTIAL:
        # No real mutation is in flight for an ordinary failed commit and
        # the shadow cleanup has already completed.  Close the journal so
        # restart recovery does not treat a safely aborted candidate as a
        # proven completion.
        coordinator._completion.mark_aborted(task.id, reason=error)
    else:
        coordinator._completion.mark_recovery_required(
            task.id,
            error=error,
            unresolved=tuple(
                str(item.get("resource"))
                for item in commit.get("conflicts", ())
                if isinstance(item, dict) and item.get("resource")
            ),
        )
    return RealityCompletionResult(
        decision=TerminationDecision(
            terminal=True,
            status=status,
            reason=error,
        ),
        branch_id=branch.id,
        error=error,
    )
