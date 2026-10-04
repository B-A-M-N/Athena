# Shadow

## Purpose

Own isolated candidate workspaces and commit/discard proof.

## Contract

Shadow branches are explicit, durable, and conflict-aware. A candidate is not
reality until the reality coordinator proves and promotes it. Approval
suspension stores the exact pending request and continuation through the
canonical approval/continuation stores; it never re-authorizes or replays a
kernel task.

`ShadowEngine.dispatcher` is the read-only binding projection for composition
and commit readiness; callers must not inspect the private dispatcher field.

- `commit_approval_gate.py` owns the operator-approval gate for a candidate
  commit. A deletion is not implied by a verified diff: verification proves a
  candidate is correct, it does not grant permission to delete a real file. A
  plan containing deletions halts for approval, and the approval is bound to a
  digest of the plan's semantics, so a plan that changes while approval is
  pending is quarantined rather than replayed against unseen work.
- `branch_recovery.py` owns restart reconciliation for persisted branches and
  is fail-closed. A branch whose verification certificate no longer validates
  is demoted to `RECOVERY_REQUIRED`/`STALE_CERTIFICATE` rather than resuming as
  verified; an in-flight branch whose shadow workspace vanished is likewise
  demoted. Neither case is silently repaired.

## Verification

Run shadow and reality integrity tests.
- `branch_records.py` owns the durable record projection for a shadow branch.
  `verification_certificate` is coerced with `dict(...)` so branches written
  before certificates became immutable mappings still load; absent approvals and
  passports round-trip as `None` rather than as empty objects that would read as
  "approved".
