# Synthesis

## Purpose

Synthesis turns verified, durable evidence into generated capability records
and proof-carrying promotion decisions.

## Ownership

`engine.py` coordinates synthesis requests; `validation.py` owns generated
discipline; `proof_ledger.py` owns evidence/proof records; `promotion.py`
owns lifecycle promotion; and `runtime.py`/`child_runtime.py` execute only
validated generated records. Synthesis must not become a second task loop or
silently bypass verification.

## Local Contracts

- Generated records remain reproducible, scoped, and tied to their dependency lock.
- Promotion requires the durable verification/proof contract.
- Runtime execution re-enters canonical capability dispatch and preserves failure semantics.
- Model-authored expectations remain task-local draft evidence; promotion
  requires immutable service-issued oracle receipts bound to exact revisions,
  result digests, and source provenance. Held-out successor comparison and
  canary rollback are evidence mechanics, not a second promotion authority.

## Verification

Run synthesis capability tests, generated-discipline tests, Ruff, and
`./scripts/architecture-lint --quiet`.

## Child DOX Index

| Path | Contract |
|------|----------|
| `engine.py` | Synthesis orchestration and generated-record construction. |
| `validation.py` | Generated validation phases: static source/contract gates, sandbox fixtures, proof evidence, and deterministic admission. |
| `sandbox_runner.py` | Disposable sandbox preparation, mediated fixture execution, and bounded retry mechanics. |
| `proof_ledger.py` | Durable proof and verification evidence. |
| `promotion.py` | Promotion and lifecycle transitions. |
| `executor.py` | Validated generated-capability invocation, failure classification, and proof/candidate persistence projection; it owns no validation or policy authority. |
| `runtime.py` | Validated generated capability execution. |
| `child_runtime.py` | Sandbox child-process lifecycle, framed IPC, and bounded retries. |

- `candidate_construction.py` builds the untrusted generated record.
  **Construction grants nothing**: a new candidate carries a fixed minimal
  effective-effect authority regardless of the effects requested, and no
  validation state at all, so a request cannot smuggle write or network
  authority in at creation time.
- `oracle_recording.py` reconciles a governed verification certificate with
  the exact candidate and observed result. The certificate must be issued by
  the governed path, must pass, and must be bound field-by-field to this
  result; an operator assertion is refused here because it belongs to the
  operator evidence path.
- `dependency_binding.py` resolves declared dependencies against the workspace
  that will actually run them. Dependencies without a workspace context are
  refused rather than run with a partially-satisfied environment.
- `validation_phases.py` owns explicit static, dependency, sandbox, and evidence phases; `Validator` coordinates those phases and does not become a second admission authority.
- `validation_cases.py` owns the fail-closed checks over a generated
  capability's validation evidence. Declared totals must agree with the
  actual case records — a self-reported `cases_passed` that disagrees with the
  cases is not evidence — and a case group with **no** cases is a failure, not
  a pass. `GeneratedCapabilityVerifier` owns only the verdict and carries no
  promotion authority.
- `negative_cases.py` derives contract-negative inputs from the declared JSON
  Schema. These are service-owned, not model-authored, so admission proves the
  same validator the dispatcher uses rejects them.
- `promotion_gates.py` owns promotion eligibility. Every gate demands evidence at
  the *target* tier -- promotion must never widen a task-only proof by changing
  metadata. Refusals return a reason and log; they do not raise.
- `generated_record.py` projects a synthetic onto its durable generated-capability
  record. `task_scope` is dropped on promotion so the widened record no longer
  looks owned by the task it came from.
- `host_admission.py` owns admission of capability calls made by generated code:
  declared-capability check plus depth, cycle, and call-budget bounds.
- `host_call_log.py` records the outcome of every mediated host call, including
  refusals -- the log is what an operator reads to reconstruct what was attempted.
- `host_bridge.py` turns one framed child request into exactly one mediated
  parent-side action, always answering with a response rather than raising.
- `runtime_framing.py`, `runtime_stderr.py`, `runtime_start.py`,
  `runtime_termination.py` own the child protocol, stderr marking, spawn, and
  process-tree teardown respectively.
