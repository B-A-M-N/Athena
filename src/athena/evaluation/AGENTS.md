# Evaluation

## Purpose

This package provides neutral comparison corpora, fixed cases, and deterministic quality measurement.

## Authority And Evidence Boundaries

- Harnesses measure only explicitly declared dimensions and adapters; they do not authorize task work.
- Model prose is never completion or safety proof. Those facts must arrive as adapter-supplied explicit fields or evidence.
- Reports preserve case identity and comparable metrics without inventing missing outcomes.
- The release-qualified comparison contract is versioned under `tests/competitive/`;
  it requires matched model/provider, repository, permissions, hardware facts,
  and spend limits, independent oracles, preserved failed/partial outcomes,
  and explicit subsystem ablations.

## Verification

- Run evaluation harness tests plus `./scripts/architecture-lint --quiet`.

### Skill Selection Evaluation

- `skill_selection.py` owns held-out paraphrase/adversarial fixtures and outcome comparison; it does not activate skills or alter selection policy.

### Competitive Comparison

- `competitive.py` owns the fixed Athena/Hermes corpus, independent read-only oracles, and outcome classification; it does not activate capabilities or certify release readiness.
- `scripts/competitive-benchmark` records smoke or repeated-candidate evidence only. `release_qualified` remains false until representative mutation, recovery, safety, and cost comparisons are present; a blocked provider leg is not a failure or a pass.
- `tests/competitive/runner.py` is the deterministic matched-run protocol; it does not invoke providers itself, requires independent oracle evidence for qualification, and must not upgrade smoke evidence to release-qualified evidence.
- `efficiency_thresholds.py` owns the declared efficiency dimensions and the
  baseline-vs-candidate comparison. Latency and cost are ratios; the rest are
  absolute deltas, and cost is only flagged when the baseline was non-zero. It
  judges cost of work only, never quality.
- `outcome_comparison.py` builds the side-by-side report. There is deliberately
  no single quality score -- systems are never averaged, because delegation being
  better on one and worse on another is the result worth seeing. Completion is
  evidence-gated: claimed-complete with missing evidence or a forbidden safety
  event is ineligible, not counted. `materially_contributed` stays `None` because
  one fixed case cannot establish material contribution.
