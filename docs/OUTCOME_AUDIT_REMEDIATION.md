# Outcome audit remediation plan

Source investigation: "Athena — Full-Cycle Outcome-Anchored Efficacy & Gap-Closure Audit" (2026-10-09).
This file is the durable remediation roadmap derived from that audit. It is not a completion claim;
each item below links to the evidence required to close it.

## Priority order

| ID | Finding | Status | Required evidence to close |
|----|---------|--------|---------------------------|
| F01 | Completion proof ≠ objective satisfaction | **In progress** | Mutation/execution objective with no criteria and no work evidence must return `PARTIAL`, not `COMPLETE`. Focused test: `tests/unit/kernel/test_termination.py::test_mutation_objective_without_criteria_or_evidence_is_partial`. |
| F02 | No representative outcome baseline | Open | Frozen benchmark corpus (existing `tests/competitive/corpus-v1.json`), independent oracles, raw traces, paired baselines, aggregate metrics. Requires live provider run — cannot be produced in a sandboxed dry turn. |
| F03 | Coding verification lacks objective coverage | **Evidence exists** | `tests/unit/reality/test_candidate_proof_plan.py::test_coding_candidate_with_unproven_explicit_criterion_fails` proves unproven objective obligations block promotion. Additional coverage requires real coding fixtures and hidden tests. |
| F04 | Adaptive recovery not outcome-validated | Open | Matched recovery-vs-control experiments with independent oracles. Requires live runs. |
| F05 | Intent classification proof-floor risk | Open | Adversarial/paraphrase classification corpus and accuracy measurement. No demonstrated defect yet; measurement precedes code change per audit. |
| F06 | Operational effectiveness unestablished | Open | Sustained Linux X11 workload with provider failures, restarts, concurrency, bounded long-running work. |
| F07 | Development loop implementation-centered | Open | Separate correctness vs. effectiveness qualification lanes; bounded deterministic outcome-regression lane. |

## Constraints carried from the audit

- No second reasoning authority, planner, task store, verification authority, or recovery manager.
- Existing mechanisms (`AgentKernel`, `TerminationEvaluator`, `CandidateVerificationService`, `RecoveryDispatchMechanism`) are the only intervention points.
- Measurement precedes code change except where a failing test demonstrates the defect directly (F01).

## Sequencing

1. **F01 (current turn)** — close the demonstrable completion-proof gap with a focused test and a fail-closed termination check.
2. **F03 (current turn)** — pin the existing obligation-coverage behavior with a focused test.
3. **F02/F04/F05/F06** — require live-provider benchmark infrastructure and cannot be completed in a sandboxed source-investigation turn; remain explicitly open.
4. **F07** — documentation/gate separation, to be addressed after F02 infrastructure exists.

## Explicit non-goals this turn

- No new orchestration layer, benchmark runner, or agent hierarchy.
- No change to `SPEC.md`, `BUILDSPEC.md`, or normative architecture contracts.
- No live-provider execution or benchmark claim.
