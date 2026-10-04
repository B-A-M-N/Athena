"""Versioned presentation DTO facts shared by hosted and native surfaces."""

from __future__ import annotations

from typing import Any, TypedDict

from athena.protocol.failure import FailureInfo  # noqa: F401 (re-exported)
from athena.presentation.failure_schema import (  # noqa: F401 (re-exported)
    ProjectionFailure,
    ProjectionFailurePayload,
    failure_envelope,
)

# Keep this value aligned with the Rust read-only decoder in
# ``native/src/main.rs``.  The bridge is a transport seam, not a second event
# schema: unsupported versions must fail visibly at that seam.
NATIVE_BRIDGE_SCHEMA_VERSION = 6
LEGACY_NATIVE_BRIDGE_SCHEMA_VERSION = 2


class ProjectionFrame(TypedDict, total=False):
    """Versioned Python-side DTO emitted to the native deserializer."""

    schema_version: int
    title: str
    conversation: list[dict[str, Any]]
    status: str
    status_message: str
    failure: ProjectionFailurePayload
    runtime_state_lost: bool
    runtime_recovery: dict[str, Any]
    self_host_phase: str
    visual_mode: str
    semantic_state: str
    system_status: str
    network_status: str
    activity_status: str
    buddy: dict[str, Any]
    active_operation: dict[str, Any] | None
    current_action: dict[str, Any]
    code_view: dict[str, Any] | None
    diagnostics: list[dict[str, Any]]
    attention_items: list[dict[str, Any]]
    instruments: list[dict[str, Any]]
    verification: dict[str, Any]
    progress: dict[str, Any]
    model_request: dict[str, Any]
    workspace_tree: list[dict[str, Any]]
    search_results: dict[str, Any] | None
    runtime_tree: list[dict[str, Any]]
    trace: list[str]
    stream_tail: list[str]
    view: dict[str, Any]
    workspace_entities: list[dict[str, Any]]
    runtime_entities: list[dict[str, Any]]
    oi: list[str]
    entities: list[dict[str, Any]]
    alerts: list[str]
    layout: dict[str, Any]
    navigation: dict[str, Any]


__all__ = [
    "LEGACY_NATIVE_BRIDGE_SCHEMA_VERSION",
    "NATIVE_BRIDGE_SCHEMA_VERSION",
    "FailureInfo",
    "ProjectionFailure",
    "ProjectionFailurePayload",
    "ProjectionFrame",
    "failure_envelope",
]
