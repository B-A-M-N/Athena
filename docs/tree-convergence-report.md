# Tree-Convergence Report

Audit scope: items 1–41 from the P0/P1/P2 convergence review.
Each feature is classified on four independent axes: whether a contract or
type exists, whether runtime authority is wired into normal execution, whether
persistence/restart preserves that authority, and whether adversarial tests
prove the boundary holds.  Claims below are backed by the current tree.

## Convergence item status (audit items 1–41)

| Feature | Contract exists | Runtime authority wired | Persistence/restart preserved | Adversarially validated |
|---|---|---|---|---|
| 1–3. Dispatcher receipt authority | yes (`DispatchReceipt` nested envelope + `causal_ref`) | yes (authority keys never trusted from executor metadata; mutation proof resolved before receipt) | n/a (receipt is per-call, not persisted across restart) | yes (forged nested/loose metadata overwritten; cache-hit fresh receipt tested) |
| 4. Disjoint-kind obligation merge | yes (`unsatisfiable` + typed `CompletionProofMode`) | yes (`merge_evidence_obligations` preserves both) | yes (persisted in `TaskExecutionPlan`) | yes (disjoint-kind and already-unsatisfiable merge tests) |
| 5. Typed work intent | yes (`WorkIntent` on plan and spec) | yes (intake derives intent once; proof follows intent, not `mutation_mode`) | yes (plan round-trip includes `work_intent` and proof mode) | partial (response/observation/execution/mutation mapping covered) |
| 6–8. Termination typed-authority | yes (`requires_evidence` property, `completion_proof_mode`) | yes (typed obligations override `observed_work`/`completion_mode`) | yes (persisted via plan) | yes (completion-mode bypass + observed-work override tests) |
| 9–11. WorkGraph resolver-only VERIFIED | yes (`EvidenceRef` defaults UNRESOLVED) | yes (VERIFIED requires resolver; no self-certification fallback) | yes (v2 VERIFIED without resolver fails closed at hydration) | yes (resolver-only transition, restart, stale tests) |
| 12. Checkpoint manifest digest | yes (`checkpoint_evidence_digest`) | yes (resolver checks id/task/revision/digest/metadata) | yes | partial (identity/stale tests) |
| 13–16. World-state durable invalidation | yes (`scope_task_id`, global API) | yes (store-first scoped invalidation) | yes | partial (empty-registry cross-task test) |
| 17–18. Claim transition transactionality | yes (IMMEDIATE transaction) | yes (status + reason in one txn) | yes | partial (crash-recovery paths tested indirectly) |
| 19. Normalized dependency relation | yes (`claim_dependencies` migration 060/062; `dependency_relation.py` owns the projection) | yes (atomic claim+dependency persistence; both the legacy path envelope and the typed envelope write relation rows) | yes | yes (relation predicate proven equal to `dependency_matches` across 15 cases; legacy-path, multi-path, wildcard-escape, and version-supersession regressions covered) |
| 20. Unbounded IN query | yes (LEFT JOIN for history) | yes | n/a | partial |
| 19b. Terminal lifecycle event identity | yes (`_lifecycle_event_id` hashes transition identity, not incidental detail) | yes | yes (restart re-emission no longer conflicts) | yes (security+crash restart-ordering regression) |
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
| 33. Model reliability aggregation | yes (`provider_usage_rows.py` owns the per-route windowed aggregation) | yes (`ROW_NUMBER() ... PARTITION BY provider, model, role`; busy candidate cannot starve another) | yes (indexed by migration 061) | partial |
| 34–35. TraceBundle + branch synthesis | yes (schema + required digest) | yes (trace-less materialization fails closed; runtime args carry no proof metadata) | yes | partial (digest mismatch, missing trace, runtime-arg purity tests) |
| 36–37. Workflow fingerprint | yes (revision + contract digest) | yes (single fingerprint helper; provenance persisted; args unchanged) | yes | partial |
| 38. Synthesis materialization outcomes | yes (`MaterializationOutcome`) | yes (success requires admitted + ACTIVE + PASSED; nonempty id) | n/a | partial |
| 39. Generated Reality binding | yes (typed `EffectClass` normalization) | yes (lowercase/canonical mutating effects require binding) | partial | partial |
| 40. Work classification as admission floor | yes (lexical classifier for isolation, not proof) | yes | n/a | partial (adversarial classification tests exist) |
| 41. Documentation convergence report | yes (this document) | n/a | n/a | n/a |

## Remaining structural debt (not safely removable now)

| Item | Debt | Why deferred |
|---|---|---|
| `strategy.py` 1524/1150 | God-module; two cohesive halves (intent classification, strategy selection) | Splitting risks regression without dedicated decomposition focus |
| `kernel/kernel.py` 2171/1719 | Large kernel class; refactor requires deep integration testing | Full decomposition needs its own multi-day effort |
| `context/retrieval.py` 881/658 | Multiple retrieval modes; size grew from TASK-scope wiring (item 28) | Splitting mid-audit risks regressions |
| `capabilities/fusion.py` 520/305 | Integration glue between dispatcher and fusion orchestrator | Needs separate boundary review |
| `kernel/inference_stream.py`, `inference_retry.py` | Still contain attempt sequencing and receipt preparation inline | Each is now a bounded mechanism module under the callable ratchet; further splits need the same parity evidence |

## Verification results (current pass)

| Gate | Result |
|---|---|
| `ruff format --check src tests` | clean (1111 files) |
| `ruff check src tests` | clean |
| `compileall -q src tests` | clean |
| `mypy src/athena` | clean (635 files) |
| `./scripts/architecture-lint --quiet` | 111 violations, all pre-existing size-ratchet debt on untouched hotspots; no functional blocker |
| Domain host reach-through | 0 remaining — `research/span_verification.py` migrated to explicit `SpanVerificationPorts`; pinned by `tests/unit/research/test_span_verification_ports.py` |
| Inference port boundary | `tests/unit/kernel/test_inference_port_boundary.py` — 15 passing; the kernel-shaped projection is deleted and cannot return |
| `pytest tests/unit tests/integration tests/crash tests/contract tests/security` | see the current run recorded in `Handoff.md` |
| Remaining known failures | host-blocked only: the git-identity guard rejects the release/git fixtures, and `uv` cannot reach PyPI (DNS) for the install-artifact lane |
| `make check` scenario gate | 97/102 passed; `PROOF-001` failed and `FUSE-007`/`RESEARCH-001`/`PROOF-002` are environment-unavailable — all four because `uv` cannot fetch `setuptools` (DNS). **Unverified**, not passing. |
