# Outcome audit remediation plan

Source investigation: "Athena — Full-Cycle Outcome-Anchored Efficacy & Gap-Closure Audit" (2026-10-09).
This file is the durable remediation roadmap derived from that audit. It is not a completion claim;
each item below links to the evidence required to close it.

## Priority order

| ID | Finding | Status | Required evidence to close |
|----|---------|--------|---------------------------|
| F01 | Completion proof ≠ objective satisfaction | **Closed** (`62b489d`) | Mutation/execution objective with no criteria and no work evidence returns `PARTIAL` with `unresolved=("objective_proof",)`. Pinned by `tests/unit/kernel/test_termination.py::test_mutation_objective_without_criteria_or_evidence_is_partial`. |
| F02 | No representative outcome baseline | **Baseline measured** (`12c2f2e` + host run) | Athena-only pilot: 42 runs across 7 frozen cases × 6 configurations, glm-5.3-flash on FreeInference. Oracle-qualified completion: 6/42 (14.3%); partial: 28/42; blocked: 8/42; failed: 0/42. No ablation delta exceeds per-config spread on a single replicate. Full report: `evidence/live-outcome-baseline.json`. | Existing `tests/competitive/corpus-v1.json` + independent oracles; provider selection, deadline, replicate isolation, prompt parity, credential isolation, and metric integrity repaired in `573f0cc`. `make live-outcome` provides Athena-only baseline mode. Live provider run needed to produce the actual baseline numbers. |
| F03 | Coding verification lacks objective coverage | **Evidence exists** | `tests/unit/reality/test_candidate_proof_plan.py::test_coding_candidate_with_unproven_explicit_criterion_fails` proves unproven objective obligations block promotion. Additional coverage requires real coding fixtures and hidden tests. |
| F04 | Adaptive recovery not outcome-validated | **Baseline measured** (`12c2f2e` + host run) | `full` vs `no-adaptive-recovery`: both achieve 1/7 qualified completion (14.3%), oracle evidence in 7/7 each. No statistically significant recovery benefit or harm on a single replicate. Matched recovery event capture present; multi-replicate comparison required for a defensible delta. | Matched recovery-vs-control via existing `RecoveryDispatchMechanism` and independent oracles. Harness repairs in `573f0cc` make this trustworthy when provider is reachable. |
| F05 | Intent classification proof-floor risk | **Closed** (`9825c52`, `a9be332`, `7c347fe`, `714cf33`) | Frozen 10-case adversarial/paraphrase corpus measured 5/10 mismatches at freeze; all fixed. Strict-xfail ratchet (`MEASURED_INTENT_MISMATCHES = set()`) ensures no regression. Corpus: `tests/corpora/intent_classification_v1.json`; gate: `tests/unit/test_intent_corpus.py`. |
| F06 | Operational effectiveness unestablished | **Infrastructure repaired** (`573f0cc`); host X11 qualification outstanding | Inherited-display input smoke and native visual smoke exist. Endurance runner exists with `make endurance`. Actual desktop session X11/Openbox acceptance and sustained live workload still required on the certified Linux envelope. | `native-input-smoke` now probes inherited X11 display before falling back to Xvfb (matching `native-visual-smoke`). `scripts/endurance-runner` exists. Actual sustained X11 trial on the certified Linux envelope is still required. |
| F07 | Development loop implementation-centered | **Closed** (`17429d2`, `079d8c7`, `a3fa795`, `e739c7e`, `573f0cc`, `570134d`) | `make check` corrected; deterministic `make outcome-regression` lane; separate `make live-outcome` opt-in lane added. Missing credentials report ENVIRONMENT_UNAVAILABLE, not success. Live evidence recorded separately from release certification. Harness provenance now includes source revision, workspace fingerprint, run identity, and matched conditions. |

## Constraints carried from the audit

- No second reasoning authority, planner, task store, verification authority, or recovery manager.
- Existing mechanisms (`AgentKernel`, `TerminationEvaluator`, `CandidateVerificationService`, `RecoveryDispatchMechanism`) are the only intervention points.
- Measurement precedes code change except where a failing test demonstrates the defect directly (F01).

## Sequencing

1. **F01/F03 (closed `62b489d`)** — demonstrable completion-proof gap closed with focused tests and a fail-closed termination check; obligation-coverage behavior pinned.
2. **F05 (closed `9825c52`–`714cf33`)** — adversarial/paraphrase corpus measured all known gaps; classifier corrected from 5/10 to 10/10 with a strict-xfail ratchet.
3. **F02/F04/F06** — measurement infrastructure fully repaired (`573f0cc`–`7ba4431`, 14 commits); structured provider preflight with failure classification, `scripts/qualification-host` allowlisted handoff launcher, `docs/HOST_QUALIFICATION.md` host commands, and `src/athena/evaluation/qualification_import.py` evidence-import boundary are wired. Live provider/display execution on the actual host remains the outstanding prerequisite.
4. **F07** — closed: `make outcome-regression` (deterministic) and `make live-outcome` (opt-in, credentials-required) are distinct lanes.

## Execution-boundary handling

The following operational instructions govern how to handle state transitions when live
qualifications cannot execute inside the current sandbox:

| State | Required behavior |
|-------|-------------------|
| Source defect identified | Implement correction and verify regression. |
| Missing benchmark mechanism | Implement smallest necessary measurement mechanism. |
| Host resource exists but is sandbox-inaccessible | Prepare an authorized host-execution handoff. |
| Host qualification executing | Consume progress/receipts through the approved interface. |
| Host resource genuinely unavailable | Record precise blocker once, preserve ready-to-run instructions. |
| Evidence returned | Validate and resume finding closure. |

A repeated blocked condition must not trigger new speculative code changes, fabricated results,
or requests to weaken execution security. The absence of host execution privileges is not something
Athena's reasoning loop should try to solve by itself.

## Explicit non-goals this turn

- No new orchestration layer, benchmark runner, or agent hierarchy.
- No change to `SPEC.md`, `BUILDSPEC.md`, or normative architecture contracts.
- No live-provider execution or benchmark claim.
