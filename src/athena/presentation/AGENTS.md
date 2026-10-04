# Presentation Contract

## Purpose

This package owns the interface-neutral projection from canonical Athena
events to bounded presentation facts, plus the serialized seam consumed by
native and hosted surfaces.

## Ownership

- `ProjectionState` is the one event-to-view reducer.
- `schema.py` owns the versioned Python bridge contract.
- `failure_schema.py` owns the structured failure envelope a frame carries; it is a
  DTO and confers no authority to retry or degrade.
- `native_bridge.py` serializes projection facts; it does not execute,
  authorize, infer, or repair runtime state. Its payload helpers
  (`operation_payload.py`, `code_diff.py`) are serialization seams, not
  secondary projections.
- Renderers may choose layout and medium, but they must not create a second
  projection or reinterpret backend truth.

## Local Contracts

- Canonical event payloads remain authoritative; presentation only bounds,
  sanitizes, and organizes observed facts.
- Capability decisions and work-graph updates are projected into the existing
  dismissible diagnostics channel; they must not create a second UI truth or
  infer readiness, policy, or generated-tool outcomes.
- Native consumes the DTO read-only and reports malformed/unsupported frames
  as structured bridge failures.
- Compatibility imports under `athena.cli` may remain temporarily, but new
  shared consumers import from this package.

## Child DOX Index

| Path | Purpose |
|------|---------|
| `projection.py` | Canonical event-to-view reducer |
| `projection_helpers.py` | Pure preview/JSON-safety helpers used by `projection.py` |
| `task_lifecycle.py` | Task/execution lifecycle reducers, subordinate to `ProjectionState` |
| `capability_decision.py` | Canonical capability-decision payload serialization |
| `operation_payload.py` | Active-operation payload serialization, including operation-owned output |
| `code_diff.py` | Typed positional diff hunks and active-line derivation |
| `execution_projection.py` | Execution/runtime/mutation/verification event reducer; subordinate to `ProjectionState`. |
| `schema.py` | Versioned native frame contract |
| `failure_schema.py` | Structured projection-failure envelope DTOs |
| `native_bridge.py` | Python serializer for the native projection DTO |
| `semantics.py` | Shared visual action vocabulary and event classification |
| `scene.py` | Normalized OI scene and runtime/workspace trees |
| `ansi_scene.py` | ANSI medium adapter for the shared scene |
| `ansi.py` | Cell-aware ANSI grid primitive |
| `layout.py` | Interface-neutral chassis geometry |
| `code_view.py` | Bounded code and diff view facts |
| `text.py` | Terminal-safe presentation text utility |
