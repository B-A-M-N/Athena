# Tree-Convergence Report

Audit scope: convergence items 1–16 plus deliberate repository-tree cleanup.
All claims below are backed by executable evidence in the current tree.

## 1. Obsolete paths removed

| Path | Reason | Evidence |
|---|---|---|
| `src/athena/execution/async_call.py` | Compatibility re-export shim; zero consumers | `rg async_call src/ tests/` → no matches |
| `src/athena/state/mutation_manager.py` | Superseded by `state/mutations.py` store; zero consumers | `rg MutationManager src/ tests/` → no matches |
| `src/athena/synthesis/trace_bundle.py` | Unwired module; removed | `TraceBundle` now lives in `protocol/fusion.py` and is carried by `SynthesisFromBranchRequest.trace` |

## 2. Modules moved/merged

| Change | Old → New | Reason |
|---|---|---|
| `SynthesisFromBranchRequest` | inline `fusion/orchestrator.py` → `protocol/fusion.py` | neutral contract owned by protocol; eliminates capabilities→fusion cycle |
| `RealitySemantics` | inline `protocol/capabilities.py` → `protocol/reality_semantics.py` | bounded module; keeps capabilities.py under its size budget |
| `EvidenceObligation` | inline `protocol/tasks.py` → `protocol/evidence.py` | bounded module |
| `canonical_http_identity`/`canonical_identity_value` | `protocol/capabilities.py` → `protocol/identity.py` | pure identity derivation separated from descriptor authority |
| `workflow_external_transaction_id` | `workflows/runs.py` → `workflows/external_effects.py` | descriptor-driven recovery; no capability-name vocabulary |
| `fallback_bundle_ids` | `context/scoring.py` → `context/fallback.py` | scoring stays pure functions |
| `response_summary` | `kernel/termination.py` → `kernel/response_summary.py` | neutral projection |
| `stats_key`/`task_class_stats` | `models/router.py`/`ranking.py` → `models/reliability.py` | bounded reliability dimensions (item 16) |
| `_record_extraction_proposals` | `research/workflow.py` → `research/span_verification.py` | extraction proposal stage (item 15) |
| `_check_invariants` | duplicate in `engine.py` + `helpers.py` → single source in `helpers.py` | duplicate authority eliminated |

## 3. Compatibility shims retained

| Shim | Consumers | Removal condition |
|---|---|---|
| `reality/sensitivity.py` | `request_risk.py`, `classification_operations.py` (pre-semantics fallback) | All built-in descriptors declare `reality_semantics` |
| `strategy.py` intent re-exports | kernel, reality, context, evidence | Consumers migrated to a neutral intent module (deferred: boundary not clean enough to justify churn) |

## 4. Duplicate authorities eliminated

- `_check_invariants` (synthesis engine + helpers) → single source
- `_SERVICE_MUTATIONS` / `{"network","service","database"}` workflow vocabulary → `ExternalEffectContract` on the descriptor
- `PROCESS_CAPABILITIES`/`PROJECT_CAPABILITIES` as *primary* Reality authority → `RealitySemantics`; vocabulary demoted to compatibility fallback
- `self._service._registry` reach-through in fusion → explicit orchestrator port; lint rule `capability-registry-reach-through` enforces
- Inline DDL in 5 subsystem stores → canonical `state/migrations/`; lint rule `ddl-outside-state` enforces

## 5. Remaining structural debt (not safely removable now)

| Item | Debt | Why deferred |
|---|---|---|
| `strategy.py` 1527/1150 | God-module; two cohesive halves (intent classification, strategy selection) | Split attempted and reverted: halves share ~15 constants + `_tokens`; boundary churn cost > ambiguity removed |
| `select_strategy()` 336/291 | Large advisory-ranking function | Cohesive mechanism; inner profile table extracted to `_ROUTE_PROFILES` |
| `context/retrieval.py` 813/658 | Pre-existing size debt | Multiple distinct retrieval modes; splitting mid-audit risks regressions without dedicated focus |
| `affordances/store.py` 665/593 | Pre-existing size debt | Persistence + backfill coupling needs its own seam review |
| `.work-rz/` debris | 22 untracked scratch files | Awaiting user approval to delete |

## 6. Verification results

| Gate | Result |
|---|---|
| `cargo build --locked --offline` | clean |
| `cargo fmt --check` | clean |
| `cargo test --offline` | 10 + 284 pass |
| Python unit suite | 2153 passed, 0 failed |
| `./scripts/architecture-lint --quiet` | 104 violations (baseline; no ratchet widened; several improved) |
| DDL outside `state/` | zero matches |
| `self._service._registry` | zero matches |
