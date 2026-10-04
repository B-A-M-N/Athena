"""Explicit resource boundary for canonical core-capability wiring."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class CoreCapabilityComposition:
    """Typed per-capability ports for core capability registration.

    Replaces the former generic service-locator proxy: each capability group
    declares exactly the resources it consumes, and required dependencies
    are constructor-required rather than discovered through ``getattr``.
    """

    # Shared execution and governance surfaces
    execution: Any
    dispatcher: Any
    policy: Any
    events: Any

    # Store surface
    store_messages: Any = None
    store_mutations: Any = None
    store_approvals: Any = None
    store_input_requests: Any = None

    # Capability-specific ports
    artifacts: Any = None
    candidate_git_view: Any = None
    failure_memory: Any = None
    context_block_store: Any = None
    pack_manager: Any = None
    capability_health: Any = None
    delegate_registry: Any = None
    delegate_session_store: Any = None
    external_delegate_manager: Any = None
    external_effect_store: Any = None
    fabric: Any = None
    knowledge: Any = None
    model_registry: Any = None
    mcp_status: Any = None
    runtime_health: Any = None
    device_provider: Any = None
    project_index_store: Any = None
    project_index_coordinator: Any = None
    run_watch_observer: Any = None
    watch_registry: Any = None
    workflow_store: Any = None
    workflow_run_store: Any = None
    synthesis: Any = None
    scratch: Any = None
    task_manager: Any = None
    resource_finalizer: Any = None
    runtime_state_root: str = ""
    config: Any = None
    secrets: Any = None
    delegation: Any = None
    research_store: Any = None
    processes: Any = None
    reality_gate: Any = None
    computer: Any = None
    browser: Any = None
    computer_health: Any = None
    browser_health: Any = None

    # Composition callbacks (injected from the service at construction)
    _shutdown_registrar: Any = None
    _forward_events_fn: Any = None
    _require_events_fn: Any = None
    _fusion_orchestrator_fn: Any = None
    _cleanup_watches_fn: Any = None
    _cleanup_affordances_fn: Any = None
    _on_mutation_fn: Any = None

    # Mutable wiring state written during registration
    optional_capability_health: dict[str, Any] = field(default_factory=dict)
    terminals: Any = None
    debugger: Any = None
    database: Any = None
    watches: Any = None
    checkpoints: Any = None

    def register_shutdown_hook(self, name: str, hook: Any) -> None:
        """Delegate shutdown-hook registration to the service."""
        if self._shutdown_registrar is not None:
            self._shutdown_registrar(name, hook)

    def forward_events(self, events: Any):
        """Return the service's event-forwarding wrapper."""
        return self._forward_events_fn(events) if self._forward_events_fn else events

    def require_events(self):
        """Return the service's required-events accessor."""
        return self._require_events_fn() if self._require_events_fn else None

    def fusion_orchestrator(self):
        """Return the service-composed Fusion orchestrator."""
        return self._fusion_orchestrator_fn() if self._fusion_orchestrator_fn else None

    def cleanup_task_watches(self, task, result=None):
        return self._cleanup_watches_fn(task, result) if self._cleanup_watches_fn else None

    def cleanup_task_affordances(self, task, result=None):
        return self._cleanup_affordances_fn(task, result) if self._cleanup_affordances_fn else None

    def on_mutation_completed(self, record):
        return self._on_mutation_fn(record) if self._on_mutation_fn else None


__all__ = ["CoreCapabilityComposition"]
