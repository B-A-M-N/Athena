"""Startup capability registration for the service lifecycle.

Split out of :class:`~athena.service.lifecycle.ServiceLifecycle` at a real
ownership boundary: the lifecycle owns *when* startup happens and in what
order; this module owns *what* gets built and registered during that startup.

Both phases here are constructors for governed owners, not decisions:

* generated capability registration restores the synthesis executor and its
  persisted proof metrics from durable events, so proof accounting survives
  a restart rather than restarting from zero;
* schedule capability registration builds the scheduler, its API, and the
  maintenance/watcher owners, then rehydrates their observers.

Neither phase authorizes a capability. Registration publishes an owner into
the registry; the canonical dispatcher and policy path remain the only route
to invoking one.
"""

from __future__ import annotations

import logging
from typing import Any

from athena.state.events import FAST_EVENT_TYPES

__all__ = ["register_generated_capabilities", "register_schedule_capabilities"]

_logger = logging.getLogger("athena.service")


async def register_generated_capabilities(
    lifecycle: Any,
    *,
    registry: Any,
    fabric: Any,
    workspace: Any,
    events: Any,
) -> None:
    """Restore generated machinery and rebuild proof metrics from events."""
    from athena.capabilities.synthesis import SynthesisCapability

    registry.register(
        SynthesisCapability(
            lifecycle.ports.synthesis,
            fabric,
            research_store=lifecycle.ports.research_store,
            scratch=lifecycle.ports.scratch,
        )
    )

    await fabric.load_persisted(
        lambda generated: lifecycle.ports.synthesis.restore_executor(
            generated,
            proof_sink=fabric.update_generated_proof,
            workspace_root=workspace.root,
        ),
        project_id=workspace.id,
        user_id=lifecycle.ports.config.cache_namespace,
        record_validator=lambda generated: lifecycle._validate_generated_record(generated),
    )
    await lifecycle.ports.synthesis.replay_event_metrics(events)
    lifecycle.ports.synthesis_event_observer = lifecycle.ports.synthesis.observe_event
    events.subscribe(
        lifecycle.ports.synthesis_event_observer,
        event_types={"CapabilityCompleted", "VerificationCompleted"},
    )


async def register_schedule_capabilities(
    lifecycle: Any,
    *,
    registry: Any,
    workspace: Any,
    task_manager: Any,
) -> None:
    """Build scheduler/maintenance owners, then register their capabilities."""
    from athena.capabilities.maintain import MaintenanceCapability
    from athena.capabilities.watch import WatchRegistry
    from athena.capabilities.schedule import ScheduleAPI, ScheduleCapability
    from athena.scheduler.scheduler import Scheduler

    cfg = lifecycle.ports.config
    events = lifecycle.ports.store_events
    scheduler = Scheduler(
        store=lifecycle.ports.store_schedules,
        task_manager=task_manager,
        readiness_guard=lifecycle.ports.require_task_ready,
        intake=lifecycle.ports.submit_spec,
        max_concurrent=cfg.scheduler_max_concurrent,
        loop_interval_seconds=cfg.scheduler_interval_seconds,
    )
    lifecycle.ports.scheduler = scheduler
    events.subscribe(
        scheduler.notify_event,
        exclude_event_types=FAST_EVENT_TYPES,
    )
    schedule_api = ScheduleAPI(scheduler, task_manager)
    lifecycle.ports.schedule_api = schedule_api
    registry.register(ScheduleCapability(schedule_api))

    if lifecycle.ports.watch_registry is None:
        lifecycle.ports.watch_registry = WatchRegistry(
            observer_runner=lifecycle.ports.run_watch_observer,
        )
    maintenance = MaintenanceCapability(
        schedule_api,
        watch_registry=lifecycle.ports.watch_registry,
        workspace=workspace,
        execution_manager=lifecycle.ports.execution,
        fabric=lifecycle.ports.fabric,
        principal_id=cfg.cache_namespace,
    )
    registry.register(maintenance)
    try:
        restored = await maintenance.rehydrate()
        if restored:
            _logger.info("rehydrated %d maintenance observers", restored)
    except Exception as exc:  # rationale: a failed observer rehydration must not abort startup
        lifecycle.ports.watch_registry.record_rehydration_failure(
            exc, contract_id="maintenance_contracts"
        )
        _logger.warning("maintenance observer rehydration failed: %s", exc)
