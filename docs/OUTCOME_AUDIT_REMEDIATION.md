# Outcome audit remediation plan

Source investigation: "Athena — Full-Cycle Outcome-Anchored Efficacy & Gap-Closure Audit" (2026-10-09).
This file is the durable remediation roadmap derived from that audit. It is not a completion claim;
each item below links to the evidence required to close it.

## Priority order

| ID | Finding | Status | Required evidence to close |
|----|---------|--------|---------------------------|
| F01 | Completion proof ≠ objective satisfaction | **Closed** (`62b489d`) | Mutation/execution objective with no criteria and no work evidence returns `PARTIAL` with `unresolved=("objective_proof",)`. Pinned by `tests/unit/kernel/test_termination.py::test_mutation_objective_without_criteria_or_evidence_is_partial`. |
| F02 | No representative outcome baseline | Open | Frozen benchmark corpus (existing `tests/competitive/corpus-v1.json`), independent oracles, raw traces, paired baselines, aggregate metrics. Requires live provider run — cannot be produced in a sandboxed dry turn. |
| F03 | Coding verification lacks objective coverage | **Evidence exists** | `tests/unit/reality/test_candidate_proof_plan.py::test_coding_candidate_with_unproven_explicit_criterion_fails` proves unproven objective obligations block promotion. Additional coverage requires real coding fixtures and hidden tests. |
| F04 | Adaptive recovery not outcome-validated | Open | Matched recovery-vs-control experiments with independent oracles. Requires live runs. |
| F05 | Intent classification proof-floor risk | **Closed** (`9825c52`, `a9be332`, `7c347fe`, `714cf33`) | Frozen 10-case adversarial/paraphrase corpus measured 5/10 mismatches at freeze; all fixed. Strict-xfail ratchet (`MEASURED_INTENT_MISMATCHES = set()`) ensures no regression. Corpus: `tests/corpora/intent_classification_v1.json`; gate: `tests/unit/test_intent_corpus.py`. |
| F06 | Operational effectiveness unestablished | Open | Sustained Linux X11 workload with provider failures, restarts, concurrency, bounded long-running work. |
| F07 | Development loop implementation-centered | **Partially closed** (`29602bd` roadmap; regression lane pending commit) | Deterministic false-completion regression now pinned in `tests/unit/evaluation/test_benchmark.py::test_false_complete_is_ineligible_even_when_status_is_complete`. Remaining: `make check` README description corrected; deterministic `make outcome-regression` lane added (false-completion ineligibility + intent-classification ratchet). Full lane separation awaits F02 live-provider infrastructure. |

## Constraints carried from the audit

- No second reasoning authority, planner, task store, verification authority, or recovery manager.
- Existing mechanisms (`AgentKernel`, `TerminationEvaluator`, `CandidateVerificationService`, `RecoveryDispatchMechanism`) are the only intervention points.
- Measurement precedes code change except where a failing test demonstrates the defect directly (F01).

## Sequencing

1. **F01/F03 (closed `62b489d`)** — demonstrable completion-proof gap closed with focused tests and a fail-closed termination check; obligation-coverage behavior pinned.
2. **F05 (closed `9825c52`–`714cf33`)** — adversarial/paraphrase corpus measured all known gaps; classifier corrected from 5/10 to 10/10 with a strict-xfail ratchet.
3. **F02/F04/F06** — require live-provider benchmark infrastructure and cannot be completed in a sandboxed source-investigation turn; remain explicitly open.
4. **F07** — documentation/gate separation, to be addressed after F02 infrastructure exists.

## Explicit non-goals this turn

- No new orchestration layer, benchmark runner, or agent hierarchy.
- No change to `SPEC.md`, `BUILDSPEC.md`, or normative architecture contracts.
- No live-provider execution or benchmark claim.
