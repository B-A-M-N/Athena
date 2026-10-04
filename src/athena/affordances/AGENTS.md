# Affordances

## Purpose

Expose truthful capability visibility and generated-surface overlays.

## Contract

Affordances describe what is available; they do not authorize, execute, or
create an autonomous reasoning loop. Keep inventory revisions and source
provenance explicit.

## Verification

Run affordance tests and `./scripts/architecture-lint --quiet`.

## Child DOX Index

| Path | Contract |
|------|----------|
| `discovery.py` | Reflection tokenization, relevance vocabulary, and dependency fingerprints; subordinate to `CapabilityFabric`. |
| `persistence.py` | Scheduled durable activation tracking and shutdown flushing; subordinate to `CapabilityFabric`. |
| `records.py` | Durable generated-record queries, ownership filters, and startup rehydration. |
| `reflection_ports.py` | Read-only descriptor, availability, prerequisite, and provenance projections; subordinate to `CapabilityFabric`. |
| `search.py` | Read-only capability relevance/ranking projection using fabric-owned descriptor and prerequisite callbacks; no inventory or authorization authority. |
| `overlay_lifecycle.py` | Generated overlay registration, revision validation, activation, supersession, deprecation, and task cleanup through explicit fabric-owned maps/store callbacks. |
| `store.py` | Durable generated records and active-family CAS; canary rollback restores the exact predecessor atomically and retains the superseded canary for audit. |
- `predecessor_validation.py` owns supersession-chain validation: predecessor
  must exist, be inside the same scope and owner, share the family, be named by
  `parent_revision` exactly, and be advanced strictly. Every rule refuses rather
  than corrects. It runs twice at different strengths -- fast pre-check, then
  again inside the write transaction -- and only the in-transaction read decides.
