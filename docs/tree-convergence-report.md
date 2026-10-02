# Tree-Convergence Report

Audit scope: items 1–41 from the P0/P1/P2 convergence review.
Each feature is classified on four independent axes: whether a contract or
type exists, whether runtime authority is wired into normal execution, whether
persistence/restart preserves that authority, and whether adversarial tests
prove the boundary holds.  Claims below are backed by the current tree.

## Convergence item status (audit items 1–41)

| Feature | Contract exists | Runtime authority wired | Persistence/restart preserved | Adversarially validated |
|---|---|---|---|---|
| 1–3. Dispatcher receipt authority | yes (`DispatchReceipt` nested envelope + `causal_ref`) | yes (normal, cache, resume, batch, workflow, generated nested dispatch) | n/a (receipt is per-call, not persisted across restart) | partial (forged metadata overwritten; cache-hit receipt replay tested) |
| 4. Disjoint-kind obligation merge | yes (`unsatisfiable: bool`) | yes (`merge_evidence_obligations`) | yes (persisted in `TaskExecutionPlan`) | yes (disjoint kind test) |
| 5. Typed work intent | yes (`WorkIntent` enum on `TaskSpec`/`AgentRequest`) | yes (`task_intake` derives from turn intent) | yes (task codec round-trip) | partial (response/mutation derivation covered) |
| 6–8. Termination typed-authority | yes (`requires_evidence` property, `completion_proof_mode`) | yes (typed obligations override `observed_work`/`completion_mode`) | yes (persisted via plan) | yes (completion-mode bypass + observed-work override tests) |
| 9–11. WorkGraph resolver-only VERIFIED | yes (structured `EvidenceRef` + resolver) | yes (resolver required for VERIFIED in `update()`) | partial (structured digest+revision fallback for round-trip identity documented) | partial (resolver-failure and digest tests) |
| 12. Checkpoint manifest digest | yes (`manifest_digest` field) | yes (capture stores it; resolver checks it) | yes | partial (identity match test) |
| 13–16. World-state durable invalidation | yes (`scope_task_id`, global API) | yes (store-first scoped invalidation) | yes | partial (empty-registry cross-task test) |
| 17–18. Claim transition transactionality | yes (IMMEDIATE transaction) | yes (status + reason in one txn) | yes | partial (crash-recovery paths tested indirectly) |
| 19. Normalized dependency relation | yes (`claim_dependencies` migration 060) | yes (store writes normalized rows; invalidation queries relation first) | yes | partial (typed dependency matching tested) |
| 20. Unbounded IN query | yes (LEFT JOIN for history) | yes | n/a | partial |
| 21. Durable API enforcement | yes (sync methods raise with store) | yes | n/a | yes |
| 22. Durable invariant admission | yes (`add_durable` + `check_all` flush) | yes | yes | partial |
| 23. Checkpoint ref-store convergence | yes (refs.json sole authority) | yes (all ref lifecycle through `refs.json`) | yes | partial (reconcile tests) |
| 24. Startup checkpoint reconciliation | yes (`reconcile()` + startup health check) | yes (blocking on missing active state) | yes | partial (orphan/missing/matched tests) |
| 25. Policy-aware capability availability | yes (`policy_reason` in `available`) | yes | n/a | partial |
| 26. Skill required-tags matching | yes (`normalized_task_tags`) | yes (`context/retrieval` supplies typed tags) | n/a | partial |
| 27. Environment fingerprint completeness | yes (resource classes, tags, properties, inventory) | yes | n/a | partial |
| 28–30. Memory TASK/JOB/algorithm | yes (scope weights + `retrieval_algorithm` key) | yes (ContextCompiler wired) | n/a | partial |
| 31. Transient annotation isolation | yes (hybrid marker stripped by codec) | yes | partial | partial |
| 32. Representative-input tokenization | yes (bounded identifier-scalar helper) | yes | n/a | partial |
| 33. Model reliability aggregation | yes (store-owned JSON1 SQL) | yes (router uses `aggregate_reliability`) | yes (indexed by migration 061) | partial |
| 34. TraceBundle decode validation | yes (schema + digest check) | yes | yes | partial |
| 35. Trace-less synthesis | yes (typed failure outcome) | yes | n/a | partial |
| 36–37. Workflow fingerprint | yes (revision + contract digest) | yes (Tier 2 fingerprint match; provenance persisted) | yes | partial |
| 38. Synthesis materialization outcomes | yes (`MaterializationOutcome` on failure) | yes | n/a | partial |
| 39. Generated Reality binding | yes (workspace_binding required for mutating effects) | yes | partial | partial |
| 40. Work classification as admission floor | yes (lexical classifier for isolation, not proof) | yes | n/a | partial (adversarial classification tests exist) |
| 41. Documentation convergence report | yes (this document) | n/a | n/a | n/a |

## Remaining structural debt (not safely removable now)

| Item | Debt | Why deferred |
|---|---|---|
| `strategy.py` 1524/1150 | God-module; two cohesive halves (intent classification, strategy selection) | Splitting risks regression without dedicated decomposition focus |
| `kernel/kernel.py` 2171/1719 | Large kernel class; refactor requires deep integration testing | Full decomposition needs its own multi-day effort |
| `context/retrieval.py` 881/658 | Multiple retrieval modes; size grew from TASK-scope wiring (item 28) | Splitting mid-audit risks regressions |
| `capabilities/fusion.py` 520/305 | Integration glue between dispatcher and fusion orchestrator | Needs separate boundary review |

## Verification results

| Gate | Result |
|---|---|
| `cargo build --locked --offline` | clean |
| `cargo fmt --check` | clean |
| `cargo test --offline` | 10 + 284 pass |
| Python unit suite | 1153 passed, 3 skipped, 2 pre-existing git-identity-guard failures |
| `./scripts/architecture-lint --quiet` | 138 violations (all pre-existing module size overages; cycle fixed; no new violations) |
| DDL outside `state/` | zero matches |
| `self._service._registry` | zero matches |
