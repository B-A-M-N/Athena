# Fusion

## Purpose

This package coordinates speculative branches, claims, checkpoints, forks, and proof-carrying synthesis.

## Authority And Evidence Boundaries

- The orchestrator coordinates governed mechanisms; it remains subordinate to kernel reasoning and canonical dispatch/policy paths.
- Fusion creates, verifies, and compares candidates; it does not promote them
  into reality. `RealityCoordinator` owns candidate→reality promotion.
- Shadow commits require invariant evidence and must never replay an uncertain partial application as success.
- Branch state is durable and auditable; invalid claims become explicitly stale rather than silently trusted.
- `synthesize_from_branch()` requires an exact verified branch/workspace identity for branch-bound callers, validates against that workspace, and persists branch/workspace/environment provenance; task-local synthesis remains on the canonical dispatcher path.
- The composed acceptance seam covers real Fusion execution followed by RealityCoordinator verification and commit; controlled Fusion-result fixtures are not sufficient evidence for that release gate.
- Parallel comparison is opt-in and bounded to four concurrent isolated candidates; selection, stale-base checks, and reality promotion remain serialized.
- Structured experiment plans are required for the experiment-shaped compare path; duplicate hypotheses are rejected before workspace allocation, and selection treats trusted acceptance evidence and unmet requirements as primary signals.
- Branch-bound generated capability and skill-candidate records retain capability revision, branch, workspace fingerprint, and task identity; they are never silently reattached to another candidate.

## Verification

- Run fusion orchestrator/worldstate tests plus `./scripts/architecture-lint --quiet`.

- `semantic_snapshot.py` owns bounded descriptive checkpoint evidence; `CheckpointManager` remains the file/retention authority and `FusionOrchestrator` only delegates this projection.
- `branch_synthesis.py` owns exact branch-bound generated-capability identity, workspace-fingerprint, environment, provenance, and admission checks; `FusionOrchestrator` only coordinates the operation and does not promote or commit.
- `invariants.py` owns declarative invariant-probe construction and canonical shadow dispatch; the orchestrator decides when the resulting set is checked.

- `reality_ports.py` declares the candidate-verification and reality-routing
  port protocols; `ports.py` assembles the dependency bundle and re-exports them.
- `comparison_evidence.py` normalizes experiment outcomes into candidate
  records and classifies branches by certificate presence; a branch without a
  certificate is failed, never trusted.
- `experiment_planning.py` owns experiment-set validation (duplicate proposals
  and hypotheses are refused) and diagnostic ranking order.
- `candidate_selection.py` owns the integrity-gated act of selecting a stored
  choice: branch exists, belongs to the task, is VERIFIED, and still carries
  the certified fingerprint. Losers are discarded only after the winner passes.
