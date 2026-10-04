"""Service stop sequence ordering.

The lifecycle retains stop ordering and unwind authority. This module owns
only the *order*; the individual teardown phases live in
:mod:`athena.service.stop_phases` so each failure mode stays independently
observable.
"""

from __future__ import annotations

from typing import Any

from athena.service.stop_phases import (
    close_durable_stores,
    close_execution_managers,
    finalize_shutdown_status,
    interrupt_running_tasks,
    release_service_references,
    run_shutdown_hooks,
    stop_background_collaborators,
    stop_packs_mcp_and_referee,
    stop_watch_and_resources,
)


async def stop(ports: Any) -> None:
    """Run the ordered shutdown phases, retaining unwind authority.

    The lifecycle owns this ordering. Each phase isolates its own failures
    and the sequence continues regardless, so one broken collaborator cannot
    strand the ones below it; what failed is recorded on ``shutdown_status``.
    """
    if not ports.started and ports.db is None:
        return

    await stop_background_collaborators(ports)
    await interrupt_running_tasks(ports)
    await stop_watch_and_resources(ports)
    await run_shutdown_hooks(ports)
    await stop_packs_mcp_and_referee(ports)
    await close_execution_managers(ports)
    await finalize_shutdown_status(ports)
    await close_durable_stores(ports)
    await release_service_references(ports)
