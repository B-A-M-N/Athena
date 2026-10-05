# Handoff — Remaining Work

> Authoritative goal: implement all audit findings from the 2026-10 convergence
> audit. This file records **what is still left**, not completed history.

## Status Vocabulary

- `DONE` — implementation and current executable evidence satisfy the item.
- `OPEN` — no authoritative implementation yet.
- `PARTIAL` — implementation exists; named residual work remains.
- `VERIFY` — code may already satisfy the contract; final requested gate evidence is missing.
- `BLOCKED_IN_SANDBOX` — host capability prevents verification in this checkout only.

## Current Branch State

- Branch: `native-tui-visuals`; dirty integration tree remains uncommitted.
- Pre-existing unrelated dirty files preserved: `.gitignore` and
  `src/athena/service/startup.py`.
- Architecture lint: **0 violations**.
- Ruff check: **All checks passed!**
- Focused verification lanes: **308 passed, 1 skipped** (bwrap-heavy skip flag).

## Audit Remediation Status (2026-10 convergence audit)

| # | Finding | Status | Evidence |
|---|---------|--------|----------|
| 1 | Dependency environments not compositionally correct | DONE | `_reinstall_command()` reconstructs every previously locked root into the candidate target before manifest recording. The sealed environment matches the lock's full package map. |
| 2 | Failed installs can contaminate later retries | DONE | Copy-on-write candidate targeting plus `_remove_unreferenced_candidate()` on all post-success faults. Fault matrix covers manifest/fsync/os.replace for Python and Node. |
| 3 | `claim_generation` not an execution fence | DONE | `finalize_with_result()` accepts `expected_claim_generation` and rejects stale owners via `TaskOwnershipLost`. Adversarial asymmetric-failure test proves worker A cannot finalize after B reclaims. |
| 4 | Kernel unowned acquisition path | DONE | `TaskManager.acquire()` renamed `acquire_for_test_only()` (non-production). Kernel `TaskLifecycle.acquire()` now uses `get_runnable()` which requires RUNNING under a worker lease. All 7 recovery/recovery callers route through `kernel.run_task` which the worker owns. |
| 5 | Persistent generated execution lacks containment | DONE | `runtime_start.py` now uses `spawn_owned_async()` (execution authority). Both ephemeral and persistent paths enforce `max_processes=64` plus memory/CPU. Double-sandbox wrap fixed (argv already carries `sandbox_argv`). |
| 6 | Delegation loses omitted-vs-default budget semantics | DONE | `decode_budget_ceiling()` in `protocol/budget_ceiling_codec.py` uses field presence. Delegation `spawn_child()` decodes to ceiling form; omitted child budget = all-None ceiling (parent authority flows through). `_merged_budget()` extracted to `tasks/delegation_budget.py`. |
| 7 | TaskManager admission ownership ambiguous | DONE | `TaskManager._admission` renamed `_readiness_guard` (validation, not transforming admission). Composition sites updated. Delegation still owns transforming admission via its own `_admission`. |
| 8 | ACP streaming divergent lifecycle | DONE | `ACPAdapter.stream()` projects `service.stream_events()` when service is bound (canonical terminal semantics, no synthetic timeout). Legacy direct-store path preserved for service-less adapters. |
| 9 | Legacy work_intent migration inconsistency | DONE | Trusted-plan merge stamps `_athena_work_intent_migrated` and syncs both the plan snapshot and top-level `work_intent` to the same resolved value. Non-trusted branch uses `execution_plan.work_intent` directly. |
| 11 | Release certification | BLOCKED_IN_SANDBOX | `scripts/release-check` requires a clean commit and writable `.git`. |

## Remaining Work

1. **Commit / PR checkpoint (BLOCKED_IN_SANDBOX).** `.git` is read-only here.
   On a writable host, commit by independent seams: task-authority persistence;
   delegation admission; work-intent synchronization; ACP projection; lease
   fencing; dependency transactionality; generated-runtime enforcement; model
   readiness; delegation budgets; validation tool identity; kernel unowned-acquisition
   removal; dependency compositional rebuild; persistent-containment convergence;
   budget-ceiling presence semantics; readiness-guard clarification; ACP canonical
   stream projection; work-intent migration stamping.

2. **Full bwrap-heavy certification lanes (BLOCKED_IN_SANDBOX).**
   `ATHENA_SKIP_BWRAP_HEAVY=1` was required for this host. The unskipped
   synthesis promotion/qualification lanes take 4–5 minutes each and pass
   individually/in order but exhibit cross-test state contamination when run
   after `test_adversarial_missions` (pre-existing, reproducible on the
   pre-session dirty baseline).

3. **Release certification (OPEN).** After a clean commit on a writable host,
   run the full release-bound matrix (backend, MCP/SDK, native, rollback,
   endurance) and update `docs/support-matrix.json` proof fields.

## Environment Notes

- `make check` fails in this sandbox because `uv` cannot write its cache to
  the read-only host cache directory and cannot reach the network. Use
  `ruff check src tests` and `PYTHONPATH=src pytest ...` directly.
- `pyte` is installed under the Python 3.12 site-packages tree, not the
  active 3.11 venv. Use `PYTHONPATH="src:/tmp/pyte_pkg"` for terminal-session
  tests, or install pyte into the active venv on a writable host.
- The host's global git `core.hooksPath` installs an identity guard that
  rejects non-canonical committers. Tests that create throwaway git repos
  set `core.hooksPath` locally to bypass it.
- Pre-existing cross-test contamination: `test_adversarial_missions` leaks
  synthesis state into subsequent `test_capsule` / `test_scratch` /
  `test_observer` files. Reproducible on the pre-session dirty baseline and
  not a regression from this session's changes.
