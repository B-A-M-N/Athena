# Verification

## Purpose

Execute operator-declared acceptance criteria inside a bounded authority
envelope and retain the resulting evidence.

## Local Contracts

- Verifier authority is bounded (observation + bounded execution only).
- A check that cannot run is a failed check, never a pass.
- Verification evidence is durable and immutable once recorded.
- Verifiers never hold secrets, privilege, publication, or computer-input
  authority.
- `command_selection.py` owns probe selection from the project command
  catalog. The catalog is the only command source: task objective text must
  never become an implicit shell execution channel.
- `objective_obligations.py` owns obligation independence and coverage. Only
  `unproven` blocks coverage; impacted tests are supporting resources
  explaining a probe, never its proof.

## Verification

Run verification tests and `./scripts/architecture-lint --quiet`.
