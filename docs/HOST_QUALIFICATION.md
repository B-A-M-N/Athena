# Host Qualification Handoff

This document describes how to execute F02/F04/F06 qualifications on the actual
host environment when sandbox restrictions prevent direct provider/display access.

## Why host execution is required

A sandboxed agent's `127.0.0.1` refers to the sandbox's own network namespace,
not the host's. Setting `DISPLAY=:0` alone does not grant access to the host's
X server transport and authorization context. The existing qualification scripts
must run as the logged-in desktop user with the actual session environment.

## Allowlisted qualification actions

`scripts/qualification-host` supports exactly these actions and no arbitrary
shell commands:

| Action | Existing execution target | Finding |
|--------|---------------------------|---------|
| `provider-preflight` | `scripts/qualification-preflight` | Provider readiness (§3) |
| `outcome-baseline` | `make live-outcome BENCHMARK_SYSTEMS=athena BENCHMARK_REPLICATES=1` | F02 |
| `recovery-comparison` | `make live-outcome` (full + no-adaptive-recovery) | F04 |
| `native-visual` | `scripts/native-visual-smoke` | F06 |
| `native-desktop` | `scripts/native-desktop-acceptance` | F06 |
| `endurance` | `make endurance` | F06 |

Each action produces a receipt under `evidence/host-qualification/<source-sha>/<run-id>/<action>.json`
with `source_sha`, `run_id`, `returncode`, and `status` (`PASS`, `FAIL`, or `ENVIRONMENT_UNAVAILABLE`).

## Running on the host

```bash
cd /home/bamn/Athena

# 1. Provider preflight (requires FREEINFERENCE_API_KEY in the host environment)
export ATHENA_COMPETITIVE_PROVIDER=freeinference
export ATHENA_COMPETITIVE_BASE_URL=http://127.0.0.1:18769/v1  # or https://freeinference.org/v1
export ATHENA_COMPETITIVE_MODEL="${FREEINFERENCE_MODEL:?Select a model}"
scripts/qualification-host provider-preflight

# 2. Athena-only outcome baseline (F02)
scripts/qualification-host outcome-baseline

# 3. Recovery comparison (F04) — full vs no-adaptive-recovery
# Use --replicates 3 or higher for a defensible recovery delta.
scripts/qualification-host recovery-comparison --replicates 3

# 4. Native visual and desktop qualification (F06)
#    Must run inside the actual graphical desktop session.
scripts/qualification-host native-visual
scripts/qualification-host native-desktop

# 5. Endurance (F06)
scripts/qualification-host endurance
```

## Evidence import

Returned receipts are validated by `src/athena/evaluation/qualification_import.py` (pending).
Importing a receipt does not automatically make its reported outcomes trustworthy;
the independent oracle and its evidence still determine task success.

## Secrets and security

The host launcher runs under the ordinary authorized user account (not root).
It does not copy credentials into task workspaces or persist their values in
reports. Receipts record endpoint hostname/port but never API keys.
