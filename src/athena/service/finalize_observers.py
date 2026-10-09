"""Post-finalization observer assembly for startup phase 7.5."""

from __future__ import annotations

from typing import Any

from athena.tasks.outcome_claims import make_outcome_claim_observer

__all__ = ["build_finalize_observers"]


def build_finalize_observers(
    *,
    store_components: Any,
    config: Any,
    ports: Any,
) -> dict[str, Any]:
    """Build knowledge, delivery, and outcome-validity observers.

    Observers are subordinate to the TaskManager finalize boundary. Failures
    are logged per-observer; they never reopen a durable terminal result.
    """
    from athena.delivery import DeliveryManager
    from athena.knowledge.pipeline import KnowledgePipeline

    knowledge = KnowledgePipeline(
        messages=store_components.messages,
        memory_store=ports.memory,
        skill_lifecycle=ports.skill_lifecycle,
        workflow_store=ports.workflow_store,
        events=store_components.events,
        principal_id=config.cache_namespace,
    )
    delivery = DeliveryManager(
        event_store=store_components.events,
        external_store=ports.external_effect_store,
        world_state_store=store_components.world_state_store,
    )
    outcome_claims = make_outcome_claim_observer(
        world_state_store=store_components.world_state_store,
    )
    return {
        "knowledge": knowledge,
        "delivery": delivery,
        "outcome_claims": outcome_claims,
    }
