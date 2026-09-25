# Competitive evaluation corpus

`corpus-v1.json` is the versioned seven-family benchmark contract. Each case
has a deterministic repository under `fixtures/`, and `oracle.py` evaluates
only the disposable workspace returned by the adapter. The runner
must use the same model/provider, starting repository, permissions, hardware
facts, and total spend limit for Athena and a pinned Hermes release. The
independent oracle is evaluated outside both run transcripts and must preserve
failed, blocked, and partial outcomes.

A local `pytest` run is not a competitive result: it validates corpus shape,
configuration coverage, deterministic normalization, and the independent-oracle
qualification gate. A live benchmark requires explicit adapters, a pinned
Hermes release, provider credentials, matched conditions, and an independent
oracle command. Adapter/model evidence is retained as `adapter_evidence` but
cannot satisfy completion by itself. A blocked adapter is not a pass or a
failure of the system under test.

`corpus_version` changes require a new file rather than editing the meaning of
an existing version. Ablation configurations disable one subsystem at a time;
reports must include subsystem underuse/ineffectiveness rather than omitting
the configuration.

## Recorded results

There is currently **no valid head-to-head matrix**. The last completed run,
`evidence/athena-vs-hermes-matrix-v2.json`, is invalidated: the fixture runner
materialized one workspace per (case, configuration) with no system component,
so Athena and Hermes shared a starting repository and whichever ran first could
leave the task solved for the other. Its per-run observations are retained as a
record of what actually happened, not as a comparison.

`run_fixture.py` now derives a per-system workspace from the adapter, and
`test_fixtures.py` asserts the two systems never share a starting repository.
A replacement matrix must be run before any competitive claim is made.

When a valid matrix exists, read it with these two counts kept separate:

- `qualified_run_count` — the run's own status plus the independent oracle
  both accept it.
- `independent_oracle_pass_count` — the independent oracle returned evidence,
  including runs the system itself reported as `partial`.

## Ablations

Each configuration is applied to the real Athena adapter: `fusion` removes the canonical Fusion capability from the task policy, `generated_tools` removes synthesis/scratch/observer capabilities, `skill_retrieval` removes the skills capability, and `activation_preflight` disables observed capability facts at context compilation. The benchmark still runs the same independent oracle for every configuration; labels alone never qualify a result.

## External prerequisite

The pinned Hermes release (`Hermes Agent v0.20.0 (2026.8.3)`) is installed and
operational on this host. In matrix v2 it completed 35 of 35 runs, so the
transport is sound; what invalidated that matrix was shared starting
repositories, not a Hermes failure. Delegation and programmatic tools stay
enabled in the compared configuration; disabling them would make any result
misleading.

The adapter still records a bounded Hermes probe that cannot produce a
verified workspace outcome as `blocked`. It preserves completed usage receipts
even if the CLI process reaches its process deadline during shutdown, but a
receipt without an independent-oracle result is never counted as completion.

## Replicates and variance

A single run per (case, configuration, system) cannot distinguish a real
subsystem effect from ordinary task variance. `--replicates N` repeats the
whole matrix N times, bounded to 1..10. Each record carries its
`replicate` index, and the ablation analysis reports:

- `per_replicate_completion_rate` — the completion rate within each replicate.
- `completion_rate_spread` — max minus min across replicates. A configuration
  whose delta from `full` is no larger than the baseline's own spread has not
  been shown to matter.
- `completion_rate_stdev` — population standard deviation across replicates.

Read a subsystem as load-bearing only when its delta exceeds the observed
spread. Do not rank two systems on a single sample.

## Wall-clock budgets

A live coding task is bounded by the corpus, not by a fixed harness constant.
Each case declares `timeout_s`, and that value is the adapter's wall-clock
budget. Two environment ceilings may only narrow a run, never extend it past
the declared case budget:

| Variable | Effect |
|----------|--------|
| `ATHENA_COMPETITIVE_ADAPTER_TIMEOUT` | Lowers the per-case adapter budget. |
| `ATHENA_COMPETITIVE_ORACLE_TIMEOUT` | Bounds the independent oracle check. The oracle never inherits the task's long budget. |
| `ATHENA_COMPETITIVE_MATRIX_TIMEOUT` | Supplies the default whole-matrix wall-clock bound. |

`--matrix-timeout` is capped at 24 hours so a 70-run matrix with per-case
submissions can complete. Any run that exhausts its declared budget is
recorded as `blocked` with the budget in its metadata; it is never retried
until it succeeds and never reported as a system failure. A prior harness
build capped every adapter at 30 seconds, which turned long tasks into
`blocked` rows and made the ablation comparison meaningless; the budget tests
in `test_cli.py` now prevent that regression.
