"""Service lifecycle mechanism for the façade (P1-10).

``start``/``_start_impl``/``stop`` moved verbatim from
``athena.service.service``. This is a subordinate mechanism, not a second
authority: the lifecycle wires and tears down resources that all remain
owned by the :class:`AthenaService` façade instance (``self.ports``) —
stores, kernel, worker, scheduler, dispatcher, compiler, recovery — and
startup stays a transaction over resources acquired in dependency order.
"""

from __future__ import annotations

from dataclasses import dataclass

from athena.affordances import CapabilityFabric
from athena.capabilities.registry import CapabilityRegistry
from athena.execution.manager import ExecutionManager
from athena.protocol.tasks import WorkspaceSpec
from athena.service.authority_composition import (
    AuthorityComponents,
    AuthorityComposer,
    AuthorityCompositionPorts,
)
from athena.service.lifecycle_ports import LifecyclePorts
from athena.service.startup_recovery import StartupRecovery, StartupRecoveryPorts
from athena.service.startup_state import StoreComponents
from athena.skills.lifecycle import SkillLifecycle
from athena.state.events import EventStore
from athena.service.lifecycle_registration import (
    register_generated_capabilities,
    register_schedule_capabilities,
)
from athena.tasks.manager import TaskManager
from typing import Any
import asyncio
import logging
import json


_logger = logging.getLogger("athena.service")


@dataclass
class FinalizerComponents:
    """Startup phase 7.5 outputs: observers bounded after task finalization."""

    knowledge: Any
    delivery: Any
    outcome_claims: Any = None


class ServiceLifecycle:
    """Owns the start/stop transaction of the service façade."""

    def __init__(self, service: Any, *, ports: LifecyclePorts | None = None) -> None:
        self.ports = ports or LifecyclePorts(service)
        self._authority_composer = AuthorityComposer(ports=AuthorityCompositionPorts(service))

    async def start(self, *, activate_runtime: bool = True) -> None:
        if self.ports.started:
            if activate_runtime and not self._runtime_active():
                await self.activate_runtime()
            return

        try:
            await self.ports.start_impl()
            if activate_runtime:
                await self.activate_runtime()
        except BaseException:
            self.ports.startup_health = {
                **self.ports.startup_health,
                "status": "failed",
                "blocking_failures": ["service_startup"],
            }
            # Startup is a transaction over resources acquired in order. The
            # service must not leak a DB, worker, poller, scheduler, client, or
            # runtime when a later stage fails.
            try:
                await asyncio.shield(self.ports.stop())
            except BaseException as cleanup_error:
                _logger.error("startup unwind failed: %s", cleanup_error, exc_info=True)
            raise

    async def _build_authorities(
        self,
        *,
        store_components: StoreComponents,
        execution: ExecutionManager,
    ) -> AuthorityComponents:
        """Startup phases 4-7: compose authorities on explicit store inputs."""
        authorities = await self._authority_composer.build(store_components, execution)
        for attr, value in {
            "_memory": authorities.memory,
            "_skills": authorities.skills,
            "_skill_lifecycle": authorities.skill_lifecycle,
            "_skill_discovery_status": authorities.skill_discovery_status,
            "_policy": authorities.policy,
            "_artifacts": authorities.artifacts,
            "_registry": authorities.registry,
            "_fabric": authorities.fabric,
            "_dispatcher": authorities.dispatcher,
            "_reality_gate": authorities.reality_gate,
            "_budgets": authorities.budgets,
            "_task_manager": authorities.task_manager,
            "_cancellations": authorities.cancellations,
        }.items():
            setattr(self.ports, attr.removeprefix("_"), value)
        return authorities

    async def _build_finalize_observers(
        self,
        *,
        store_components: StoreComponents,
    ) -> FinalizerComponents:
        """Startup phase 7.5: post-finalization observers."""
        from athena.service.finalize_observers import build_finalize_observers

        observers = build_finalize_observers(
            store_components=store_components,
            config=self.ports.config,
            ports=self.ports,
        )
        self.ports.knowledge = observers["knowledge"]
        self.ports.delivery = observers["delivery"]
        return FinalizerComponents(
            knowledge=observers["knowledge"],
            delivery=observers["delivery"],
            outcome_claims=observers["outcome_claims"],
        )

    async def _validate_startup_readiness(self) -> None:
        """Check deployment capability and durable intake contracts."""
        capability_profile = await self.ports.validate_required_capabilities()
        self.ports.startup_health["checks"]["capability_profile"] = capability_profile
        if capability_profile.get("status") != "ok":
            missing = ", ".join(
                f"{item['id']}: {item['reason']}" for item in capability_profile.get("missing", ())
            )
            raise RuntimeError(f"required capability profile is not ready: {missing}")
        intake_recovery = await self.ports.reconcile_created_intake()
        self.ports.startup_health["checks"]["task_intake"] = {
            "status": "degraded" if intake_recovery["quarantined"] else "ok",
            "blocking": bool(intake_recovery["quarantined"]),
            **intake_recovery,
        }

    async def _validate_generated_record(self, generated: Any) -> bool:
        """Retain current records; persist stale state and reject stale proof."""
        status = await self.ports.synthesis.evidence_status(
            generated,
            self.ports.research_store,
        )
        if status["status"] == "CURRENT":
            return True
        owner = (
            generated.project_scope if generated.scope.value == "project" else generated.user_scope
        ) or str(generated.provenance.get("owner") or "")
        if owner and self.ports.generated_store is not None:
            try:
                await self.ports.generated_store.transition(
                    generated.id,
                    "STALE",
                    owner=owner,
                    reason=json.dumps(status, sort_keys=True),
                )
            except (KeyError, OSError, RuntimeError, TypeError, ValueError) as exc:
                _logger.warning(
                    "could not persist stale generated capability %s: %s",
                    generated.id,
                    exc,
                )
        return False

    async def _register_generated_capabilities(
        self,
        *,
        registry: CapabilityRegistry,
        fabric: CapabilityFabric,
        workspace: WorkspaceSpec,
        events: EventStore,
    ) -> None:
        await register_generated_capabilities(
            self,
            registry=registry,
            fabric=fabric,
            workspace=workspace,
            events=events,
        )

    async def _register_schedule_capabilities(
        self,
        *,
        registry: CapabilityRegistry,
        workspace: WorkspaceSpec,
        task_manager: TaskManager,
    ) -> None:
        await register_schedule_capabilities(
            self,
            registry=registry,
            workspace=workspace,
            task_manager=task_manager,
        )
    def _bind_pack_lifecycle(
        self,
        *,
        skill_lifecycle: SkillLifecycle,
        workspace: WorkspaceSpec,
        events: EventStore,
        task_manager: TaskManager,
    ) -> None:
        """Bind pack integrations to the live canonical service authorities."""
        self.ports.pack_manager.lifecycle.bind_integrations(
            skill_lifecycle=skill_lifecycle,
            workflow_store=self.ports.workflow_store,
            fabric=self.ports.fabric,
            dispatcher=self.ports.dispatcher,
            mcp_adapter=self.ports.mcp,
            mcp_client_sink=self.ports.mcp_clients.append,
            event_store=events,
            hook_outbox=self.ports.pack_hook_outbox,
            task_intake=self.ports.submit,
            task_lookup=task_manager.get,
            workspace=workspace,
        )

    async def _rehydrate_enabled_packs(self, *, task_manager: TaskManager) -> None:
        """Rehydrate packs, replay hooks, and quarantine dependent tasks."""
        lifecycle = self.ports.pack_manager.lifecycle
        try:
            activated = await lifecycle.rehydrate_enabled()
            await lifecycle.replay_hook_outbox()
            await lifecycle.start_hook_dispatcher()
            failures = lifecycle.rehydration_failures()
            unavailable = {str(item["pack_id"]) for item in failures}
            quarantined = await self.ports.quarantine_tasks_for_packs(
                task_store=self.ports.store_tasks,
                task_manager=task_manager,
                unavailable=unavailable,
            )
            self.ports.startup_health["checks"]["enabled_packs"] = {
                "status": "degraded" if failures else "ok",
                "blocking": False,
                "activated": activated,
                "failures": failures,
                "quarantined_tasks": quarantined,
            }
        except Exception as exc:
            _logger.warning("enabled capability-pack rehydration failed: %s", exc)
            self.ports.startup_health["checks"]["enabled_packs"] = {
                "status": "degraded",
                "blocking": False,
                "error": str(exc),
            }

    async def _run_startup_recovery(self, *, coordinator: Any, finalizer: Any) -> None:
        """Reconcile durable resource, task, provider, and external sagas."""
        result = await StartupRecovery(
            StartupRecoveryPorts(
                events=self.ports.store_events,
                tasks=self.ports.store_tasks,
                mutations=self.ports.store_mutations,
                execution_store=self.ports.store_executions,
                runtime_sessions=self.ports.store_runtime_sessions,
                execution=self.ports.execution,
                task_manager=self.ports.task_manager,
                pending_finalization_store=self.ports.pending_finalization_store,
            )
        ).reconcile(coordinator=coordinator, finalizer=finalizer)
        self.ports.startup_health["checks"]["resource_obligations"] = {
            "status": "ok" if result.resource_health["unresolved_count"] == 0 else "degraded",
            "blocking": result.resource_health["unresolved_count"] > 0,
            "unresolved_count": result.resource_health["unresolved_count"],
        }
        self.ports.startup_health["checks"]["pending_finalizations"] = {
            "status": "ok" if result.pending_remaining == 0 else "degraded",
            "blocking": result.pending_remaining > 0,
            "recovered": result.pending_recovered,
            "remaining": result.pending_remaining,
        }
        if result.completion_recovered:
            _logger.info("recovered proven reality completions: %d", result.completion_recovered)
        # Checkpoint-ledger reconciliation runs before worker startup.
        # Missing active-owned state must block startup, not silently continue.
        checkpoints = getattr(self.ports, "checkpoints", None)
        if checkpoints is not None and hasattr(checkpoints, "reconcile"):
            checkpoint_report = await checkpoints.reconcile()
            missing = checkpoint_report.get("missing") or []
            self.ports.startup_health["checks"]["checkpoints"] = {
                "status": "failed" if missing else "ok",
                "blocking": bool(missing),
                "missing": missing,
                "orphaned": checkpoint_report.get("orphaned") or [],
                "matched": checkpoint_report.get("matched") or [],
            }
            if missing:
                raise RuntimeError(
                    "checkpoint startup reconciliation found missing active state: "
                    + ", ".join(sorted(missing))
                )
        self.ports.recovery_status = result.recovery_status
        self.ports.recovery_summary = result.recovery_summary
        self.ports.recovery_error = result.recovery_error
        if any(result.recovery_summary.values()):
            _logger.info("crash recovery reconciled: %s", result.recovery_summary)

    async def _reconcile_provider_sagas(self) -> None:
        """Replay task-side provider outcomes before worker startup."""
        provider_recovery = await self.ports.reconcile_provider_outcomes()
        unresolved_provider = await self.ports.model_response_store.list_unresolved_attempts()
        self.ports.provider_recovery_health = {
            "state": "degraded" if unresolved_provider else "ready",
            "unresolved_count": len(unresolved_provider),
            "replayed": provider_recovery["replayed"],
            "error": None,
        }
        self.ports.startup_health["checks"]["provider_outcomes"] = {
            "status": "degraded" if unresolved_provider else "ok",
            "blocking": bool(unresolved_provider),
            "unresolved_count": len(unresolved_provider),
            "replayed": provider_recovery["replayed"],
        }

    async def _reconcile_external_sagas(self) -> None:
        """Fail closed if transaction, fusion, or external receipts are uncertain."""
        events = self.ports.store_events

        transaction_recovered = await self.ports.reality_gate.reconcile_startup()
        if transaction_recovered:
            _logger.warning("transactional work requires reconciliation: %d", transaction_recovered)
        shadow_recovered = await self.ports.shadow_engine().reconcile_startup(events)
        if shadow_recovered:
            _logger.warning("fusion branches require reconciliation: %d", shadow_recovered)
        external_recovered = await self.ports.external_effect_store.reconcile_startup()
        if external_recovered:
            _logger.warning(
                "external effects require operator reconciliation: %d",
                len(external_recovered),
            )
            for receipt in external_recovered:
                evidence = dict((receipt.get("response") or {}).get("recovery") or {})
                await events.append_event(
                    "ExternalEffectRecoveryRequired", evidence, task_id=receipt.get("task_id")
                )

    def _runtime_active(self) -> bool:
        return bool(getattr(self._authority_composer, "_runtime_active", False)) or bool(
            self.ports._runtime_active
        )

    async def _start_impl(self) -> None:
        """Acquire service resources in dependency order; ``start`` unwinds.

        Runtime producers (worker, scheduler loop, watch poller, MCP
        supervisor, hook dispatcher) are deliberately NOT started here:
        ``activate_runtime`` owns them so control-plane commands can inspect
        and mutate durable state without consuming queued work.
        """
        from athena.service.startup import StartupPhaseRunner

        await StartupPhaseRunner(self).run(start_runtime=False)

    async def activate_runtime(self) -> None:
        """Start background producers after the service graph is initialized."""
        if not self.ports.started:
            await self.start(activate_runtime=True)
            return
        if self.ports._runtime_active:
            return
        from athena.state.events import FAST_EVENT_TYPES
        from athena.tasks.worker import TaskWorker, WorkerConfig

        task_manager = self.ports.task_manager
        kernel = self.ports.kernel
        scheduler = self.ports.scheduler
        if task_manager is None or kernel is None or scheduler is None:
            raise RuntimeError("AthenaService runtime cannot activate before initialization")
        cfg = self.ports.config

        # These supervisors are ambient producers. Keep them out of passive
        # control-plane startup and start them only for a live service.
        await self.ports.start_mcp_supervisor()
        pack_manager = self.ports.pack_manager
        if pack_manager is not None:
            await pack_manager.start_hook_dispatcher()
        events = self.ports.store_events
        if events is not None and not self.ports._scheduler_event_subscribed:
            events.subscribe(scheduler.notify_event, exclude_event_types=FAST_EVENT_TYPES)
            self.ports._scheduler_event_subscribed = True

        # Packs and any dependent resumable tasks are settled before a worker
        # can claim fresh work.
        worker = TaskWorker(
            task_manager=task_manager,
            kernel=kernel,
            config=WorkerConfig(
                max_parallel=cfg.max_parallel_tasks,
                lease_duration_seconds=cfg.worker_lease_duration_seconds,
                lease_renewal_divisor=cfg.worker_lease_renewal_divisor,
            ),
        )
        self.ports.worker = worker
        task_manager.set_wakeup_callback(worker.notify)
        self.ports.worker_task = asyncio.create_task(worker.run_forever())

        await scheduler.start()
        self.ports.watch_poll_task = asyncio.create_task(self.ports.poll_watches())
        self.ports._runtime_active = True

    async def stop(self) -> None:
        """Run the canonical stop transaction through extracted phases."""
        from athena.service.stop_sequence import stop

        await stop(self.ports)
