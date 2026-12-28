"""External-delegate, pack, schedule, and Aviarchy integration surface.

Extracted from :mod:`athena.service.service` at the delegation boundary
(Athena D-1 size-budget extraction): the facade delegates to the delegate
registry, pack API, schedule API, direct execution, task observation /
interaction collaborators, and the Aviarchy integration stores; this mixin
owns those caller-facing operations so the composition root stays within
its module budget. No behavior change — methods moved verbatim.
"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import TYPE_CHECKING, Any, Mapping

from athena.protocol.policy import ApprovalScope
from athena.protocol.tasks import TaskSpec, TaskStatus
from athena.state.execution_outcomes import ExecutionProposalUnknown
from athena.protocol.events import EV

if TYPE_CHECKING:
    from athena.kernel.continuations import ContinuationStore
    from athena.state.approvals import ApprovalStore

_logger = logging.getLogger("athena.service")




class ServiceDelegateMixin:
    """Delegation, pack, schedule, and Aviarchy integration operations."""

    def register_external_delegate(self, spec, *, connector=None) -> None:
        """Register a host-configured ACP/A2A/OpenAI delegate.

        Registration is host-side configuration; model input can select only
        specialists already present in this registry.
        """
        self._delegate_registry.register(spec, connector=connector)

    async def execute_direct(
        self,
        source: str,
        *,
        language: str = "shell",
        cwd: str | None = None,
        session_id: str | None = None,
        inject_into_context: bool = True,
        on_approval=None,
    ) -> dict:
        """Execute code directly WITHOUT routing through the model loop.

        Used by the CLI ``!``/``!!`` shell escapes. The execution still flows
        through the canonical registry -> policy -> capability path and can
        request approval, but bypasses AgentKernel inference. ``on_approval``
        is an optional async callback receiving ``(approval_id, scopes)``;
        interfaces use it to collect the human decision without making the
        service own presentation concerns.

        Args:
            source: The code/shell command to execute.
            language: Runtime language (``shell``, ``python``, ``node``, ...).
            cwd: Working directory (must be within workspace root).
            session_id: Optional session to record the execution against.
            inject_into_context: If True, the result is recorded as a capability
                result that future model turns may use (the ``!`` form). If
                False, the result is recorded for audit but excluded from future
                model context (the ``!!`` form).
            on_approval: Optional async ``(approval_id, scopes)`` decision hook.

        Returns:
            A result dict with ``exit_code``, ``stdout``, ``stderr``, ``status``.
        """
        return await self._direct_execution.execute_direct(
            source,
            language=language,
            cwd=cwd,
            session_id=session_id,
            inject_into_context=inject_into_context,
            on_approval=on_approval,
        )

    async def run_task(self, task_id: str) -> TaskSpec:
        return await self._task_api.run_task(task_id)

    async def wait_for(self, task_id: str, *, timeout: float | None = None) -> TaskSpec:
        return await self._task_api.wait_for(task_id, timeout=timeout)

    async def refresh_file_backed_skills(self) -> dict[str, Any]:
        """Refresh configured skill files and reconcile only new versions."""
        skills = self._skills
        if skills is None:
            return {"status": "unavailable", "refreshed": 0, "installed": 0, "conflicts": []}
        return await skills.refresh_file_backed()

    async def _refresh_skill_event(self, result: Mapping[str, Any]) -> None:
        events = self._store_events
        if events is not None:
            await events.append_event(
                "SkillFilesRefreshed",
                {
                    "status": result.get("status"),
                    "refreshed": result.get("refreshed", 0),
                    "installed": result.get("installed", 0),
                    "conflicts": list(result.get("conflicts") or ()),
                },
            )

    async def get_task(self, task_id: str) -> TaskSpec:
        return await self._task_observation.get_task(task_id)

    async def list_tasks(self, status: TaskStatus | None = None) -> list[dict]:
        return await self._task_observation.list_tasks(status)

    async def list_jobs(self, *, enabled_only: bool = False) -> list[dict]:
        return await self._task_observation.list_jobs(enabled_only=enabled_only)

    async def list_workflows(self, *, task_id: str | None = None) -> list[dict[str, Any]]:
        return await self._task_observation.list_workflows(task_id=task_id)

    async def inspect_workflow(
        self, workflow_id: str, *, task_id: str | None = None
    ) -> dict[str, Any] | None:
        return await self._task_observation.inspect_workflow(workflow_id, task_id=task_id)

    async def job_set_enabled(self, job_id: str, enabled: bool) -> bool:
        if self._store_schedules is None:
            return False
        return await self._store_schedules.set_enabled(job_id, enabled)

    async def job_run_now(self, job_id: str) -> str | None:
        if self._scheduler is None:
            return None
        return await self._scheduler.run_now(job_id)

    async def grant_job_control(
        self,
        job_id: str,
        task_id: str,
        *,
        principal_id: str | None = None,
        project_id: str | None = None,
        operations: tuple[str, ...] = ("inspect", "update", "enable", "disable", "run"),
        expires_at: str | None = None,
    ) -> dict[str, Any] | None:
        """Grant a schedule lease to a task through the operator API.

        The lease is bound to the task identity; no bearer token is returned
        to model-visible context.
        """
        if self._schedule_api is None:
            return None
        from athena.capabilities.schedule import ScheduleControl

        return await self._schedule_api.grant_control(
            job_id,
            control=ScheduleControl(origin="user_direct"),
            principal_id=principal_id,
            project_id=project_id,
            task_id=task_id,
            operations=operations,
            expires_at=expires_at,
        )

    async def revoke_job_control(self, job_id: str) -> bool:
        """Revoke a task-bound schedule lease through the operator API."""
        if self._schedule_api is None:
            return False
        from athena.capabilities.schedule import ScheduleControl

        return await self._schedule_api.revoke_control(
            job_id,
            control=ScheduleControl(origin="user_direct"),
        )

    async def list_packs(self, query: str | None = None) -> list[dict[str, Any]]:
        return await self._pack_api.list(query)

    async def inspect_pack(self, pack_id: str) -> dict[str, Any] | None:
        return await self._pack_api.inspect(pack_id)

    async def install_pack(self, source_path: str, *, enable: bool = True) -> dict[str, Any]:
        return await self._pack_api.install(source_path, enable=enable)

    async def enable_pack(self, pack_id: str) -> dict[str, Any]:
        return await self._pack_api.enable(pack_id)

    async def disable_pack(self, pack_id: str) -> dict[str, Any]:
        return await self._pack_api.disable(pack_id)

    async def remove_pack(self, pack_id: str) -> bool:
        return await self._pack_api.remove(pack_id)

    async def get_result(self, task_id: str):
        return await self._task_observation.get_result(task_id)

    async def stream_events(self, task_id: str, after_sequence: int = 0):
        async for event in self._task_observation.stream_events(task_id, after_sequence):
            yield event

    async def stream_all(self, after_rowid: int = 0, limit: int = 200):
        async for event in self._task_observation.stream_all(after_rowid=after_rowid, limit=limit):
            yield event

    async def get_task_status(self, task_id: str) -> str | None:
        return await self._task_observation.get_task_status(task_id)

    async def cancel(self, task_id: str, reason: str = "cancelled by user") -> TaskStatus:
        return await self._interaction.cancel(task_id, reason)

    async def interrupt(self, task_id: str, reason: str = "externally interrupted") -> TaskStatus:
        return await self._interaction.interrupt(task_id, reason)

    async def steer_task(
        self,
        task_id: str,
        text: str,
        *,
        principal_id: str | None = None,
        source_task_id: str | None = None,
    ) -> dict[str, Any]:
        return await self._task_steering.steer(
            task_id,
            text,
            principal_id=principal_id,
            source_task_id=source_task_id,
        )

    async def pending_input(self, task_id: str) -> dict | None:
        return await self._interaction.pending_input(task_id)

    async def provide_input(self, task_id: str, answer: str) -> None:
        return await self._interaction.provide_input(task_id, answer)

    async def find_task_by_submission_id(self, submission_id: str, *, principal_id: str = "aviarchy", request_digest: str | None = None) -> str | None:
        """Resolve the task bound to a client submission identity (AVI-R88-003/004).

        The authoritative index is the exact, uniquely-indexed
        ``task_submission_bindings`` table — never a JSON metadata LIKE scan.
        A different request digest under the same identity is a CONFLICT.
        """
        store = self._store_submission_bindings
        if store is None:
            raise RuntimeError("submission binding store is unavailable in this deployment")
        if request_digest is None:
            # No digest to match: return the binding only when it exists
            # (the caller accepts whichever work the identity is bound to).
            binding = await store.find(principal_id=principal_id, submission_id=submission_id)
            return binding["task_id"] if binding else None
        return await store.task_for(principal_id=principal_id, submission_id=submission_id, request_digest=request_digest)

    async def bind_task_submission_id(self, task_id: str, submission_id: str, *, principal_id: str = "aviarchy", request_digest: str) -> dict:
        """Atomically bind a client submission identity to a task (AVI-R88-003).

        The binding and its canonical request digest commit in one
        transaction; the first commit wins, a conflicting digest refuses.
        """
        store = self._store_submission_bindings
        if store is None:
            raise RuntimeError("submission binding store is unavailable in this deployment")
        binding, created = await store.reserve(
            principal_id=principal_id,
            submission_id=submission_id,
            request_digest=request_digest,
            task_id=task_id,
        )
        if not created and binding["task_id"] != task_id:
            from athena.state.task_submission_bindings import SubmissionIdentityConflict
            raise SubmissionIdentityConflict(
                f"submission identity {submission_id!r} is already bound to task {binding['task_id']!r}"
            )
        return binding

    async def record_execution_outcome(
        self,
        *,
        task_id: str,
        outcome_id: str,
        proposal_id: str | None = None,
        execution_id: str | None = None,
        transition_id: str | None = None,
        disposition: str,
        summary: str | None = None,
        evidence: Any = None,
        artifacts: Any = None,
    ) -> dict[str, Any]:
        """Durably ingest one external-execution outcome (AVI-R87-012).

        The outcome MUST belong to an existing task: Athena's conversational
        context correlates it through the task that proposed the work.
        Delivery is idempotent by ``outcome_id`` — an identical redelivery
        returns the ORIGINAL receipt; conflicting content under the same
        identity raises :class:`ExecutionOutcomeConflict`.
        """
        if self._store_execution_outcomes is None:
            raise RuntimeError("execution outcome ingestion is unavailable in this deployment")
        task = await self.get_task(task_id)
        if task is None:
            raise KeyError(f"task {task_id!r} not found")
        # AVI-R89-011: the COMPLETE trusted relationship is REQUIRED for a
        # governed Aviarchy execution outcome — proposal identity and
        # execution identity are not optional fields that bypass
        # validation when absent. The outcome resolves the EXACT
        # registered relationship (AVI-R88-012).
        if not proposal_id:
            raise ExecutionProposalUnknown(
                "a governed execution outcome must name its originating proposal; "
                "an outcome without proposal correlation cannot be ingested"
            )
        if not execution_id:
            raise ExecutionProposalUnknown(
                "a governed execution outcome must name its Aviarchy execution identity"
            )
        proposals = self._store_execution_proposals
        if proposals is None:
            raise RuntimeError("proposal correlation store is unavailable in this deployment")
        registration = await proposals.resolve(proposal_id)
        if registration is None:
            raise ExecutionProposalUnknown(
                f"proposal {proposal_id!r} was never admitted against task {task_id!r}; "
                "an outcome may only be delivered for a durably registered proposal"
            )
        if registration.get("task_id") != task_id:
            raise ExecutionProposalUnknown(
                f"proposal {proposal_id!r} belongs to task {registration.get('task_id')!r}, "
                f"not {task_id!r}; an outcome may not be redirected to another task"
            )
        if registration.get("execution_id") and registration["execution_id"] != execution_id:
            raise ExecutionProposalUnknown(
                f"proposal {proposal_id!r} is correlated with execution "
                f"{registration['execution_id']!r}, not {execution_id!r}"
            )
        receipt, created = await self._store_execution_outcomes.ingest(
            outcome_id=outcome_id,
            task_id=task_id,
            proposal_id=proposal_id,
            execution_id=execution_id,
            disposition=str(disposition),
            summary=summary,
            evidence=list(evidence or []),
            artifacts=list(artifacts or []),
        )
        # AVI-R89-009: the outcome is ALSO an immutable lifecycle
        # TRANSITION for the execution. Execution identity and
        # transition identity are separate: an unresolved
        # (`outcome-unknown`) transition is legitimately followed by a
        # confirmed terminal transition for the SAME execution; a
        # contradictory terminal transition is refused. The transition
        # id defaults to a deterministic per-execution disposition
        # identity, overridable by the caller's explicit transition id.
        transitions = self._store_execution_transitions
        transition_receipt = None
        if transitions is not None:
            # AVI-R90-010: the client's explicit transition identity is
            # authoritative when supplied; the deterministic default keeps
            # per-execution disposition identity for callers that do not
            # allocate one.
            transition_id = transition_id or f"aviarchy-transition:{execution_id}:{disposition}"
            try:
                transition_receipt, _transition_created = await transitions.record(
                    transition_id=transition_id,
                    execution_id=str(execution_id),
                    task_id=task_id,
                    proposal_id=proposal_id,
                    disposition=str(disposition),
                    summary=summary,
                    evidence=list(evidence or []),
                    artifacts=list(artifacts or []),
                )
            except Exception as transition_error:
                from athena.state.execution_outcomes import ExecutionTransitionConflict

                if isinstance(transition_error, ExecutionTransitionConflict):
                    # A contradictory terminal transition is a VERDICT
                    # (409 at the transport), not a persistence failure.
                    raise
                _logger.warning(
                    "execution outcome %s recorded but its lifecycle transition could not be "
                    "persisted (reconciliation liability): %s",
                    receipt["outcome_id"], transition_error,
                )
        if created:
            # AVI-R88-011: the visibility event is part of the ingestion
            # contract, not best-effort. A failed append leaves the outcome
            # publication-PENDING: the acknowledgment records that the
            # EVENT is still owed, and reconciliation retries the
            # publication until the event exists. Receiving an outcome,
            # recording it and integrating it into conversational context
            # are different facts — the receipt's ``event_published``
            # field distinguishes them.
            events = self._store_events
            if events is not None:
                try:
                    await events.append_event(
                        EV["EXECUTION_OUTCOME_RECORDED"],
                        {
                            "outcome_id": receipt["outcome_id"],
                            "execution_id": execution_id,
                            "disposition": receipt["disposition"],
                            "summary": receipt.get("summary"),
                        },
                        task_id=task_id,
                    )
                    await self._store_execution_outcomes.mark_event_published(receipt["outcome_id"])
                except Exception as publish_error:  # noqa: BLE001 - durability is committed; the EVENT stays a recoverable obligation
                    receipt = {**receipt, "event_published": False}
                    _logger.warning(
                        "execution outcome %s recorded but its visibility event is PENDING publication: %s",
                        receipt["outcome_id"], publish_error,
                    )
        elif not receipt.get("event_published", True):
            # An identical redelivery of a publication-PENDING outcome
            # RETRIES the publication — the obligation is recoverable,
            # never silently dropped.
            await self._retry_outcome_publication(receipt, task_id, execution_id)
        response = {**receipt, "created": created}
        if transition_receipt is not None:
            response["transition"] = {
                "transition_id": transition_receipt["transition_id"],
                "sequence": transition_receipt["sequence"],
                "disposition": transition_receipt["disposition"],
            }
        return response

    async def _retry_outcome_publication(self, receipt: dict[str, Any], task_id: str, execution_id: str | None) -> None:
        """The recoverable event-publication obligation (AVI-R88-011)."""
        events = self._store_events
        store = self._store_execution_outcomes
        if events is None or store is None:
            return
        try:
            await events.append_event(
                EV["EXECUTION_OUTCOME_RECORDED"],
                {
                    "outcome_id": receipt["outcome_id"],
                    "execution_id": execution_id,
                    "disposition": receipt["disposition"],
                    "summary": receipt.get("summary"),
                },
                task_id=task_id,
            )
            await store.mark_event_published(receipt["outcome_id"])
        except Exception as publish_error:  # noqa: BLE001 - the obligation survives; reconciliation retries
            _logger.warning(
                "execution outcome %s event publication retry failed: %s",
                receipt["outcome_id"], publish_error,
            )

    async def reconcile_outcome_publications(self) -> int:
        """AVI-R88-011: retry every publication-PENDING outcome until its
        visibility event exists. Returns the count still pending."""
        store = self._store_execution_outcomes
        if store is None:
            return 0
        pending = await store.list_publication_pending()
        still_pending = 0
        for receipt in pending:
            try:
                await self._retry_outcome_publication(receipt, receipt["task_id"], receipt.get("execution_id"))
                refreshed = await store.get(receipt["outcome_id"])
                if refreshed is not None and not refreshed.get("event_published", False):
                    still_pending += 1
            except Exception:  # noqa: BLE001 - one outcome's failure never blocks the rest
                still_pending += 1
        return still_pending

    async def register_execution_proposal(
        self,
        *,
        task_id: str,
        proposal_id: str,
        execution_id: str | None = None,
    ) -> dict[str, Any]:
        """Durably bind a proposal to the originating task and its Aviarchy
        execution (AVI-R88-012 / AVI-R89-010). Called by the integration at
        admission time — outcome ingestion resolves this exact relationship.

        The relationship is IMMUTABLE: re-registration of the same
        relationship is an idempotent no-op; a conflicting task or
        execution identity raises :class:`ExecutionProposalConflict`.
        Returns the relationship actually committed by the repository.
        """
        from athena.state.execution_outcomes import ExecutionProposalConflict

        proposals = self._store_execution_proposals
        if proposals is None:
            raise RuntimeError("proposal correlation store is unavailable in this deployment")
        # ExecutionProposalConflict propagates: the transport maps it to a
        # 409 (a conflicting relationship is a verdict, not a crash).
        return await proposals.register(proposal_id=proposal_id, task_id=task_id, execution_id=execution_id)

    async def approve(self, approval_id: str, *, granted: bool, scope: str | None = None) -> None:
        return await self._interaction.approve(approval_id, granted=granted, scope=scope)

    async def _mark_approval_recovery(
        self, task_id: str | None, approval_id: str, error: BaseException
    ) -> None:
        return await self._interaction.mark_approval_recovery(task_id, approval_id, error)

    def _install_grant(
        self,
        approval_id: str,
        task_id: str | None,
        metadata: dict,
        scope: str | None = None,
        first: ApprovalScope | None = None,
        expires_at: datetime | None = None,
    ) -> None:
        return self._interaction.install_grant(
            approval_id,
            task_id,
            metadata,
            scope=scope,
            first=first,
            expires_at=expires_at,
        )

