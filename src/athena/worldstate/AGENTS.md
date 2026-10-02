# World State

## Purpose

This package owns execution-grounded claims, invariants, and structured task reality.

## Authority And Evidence Boundaries

- Claims persist only with executable evidence and become stale when dependent workspace truth changes.
- `InvariantSet` is a pre-commit gate for speculative branches, not a per-mutation runtime policy owner.
- Stores observe and persist state; they never execute work or invent successful claims.
- `durable_claims.py` owns the durable-first async mixin used by the production claim registry; the sync base methods are explicitly ephemeral/test.
- `dependencies.py` owns neutral typed dependency refs, changes, and match semantics shared by memory and storage layers.
- `invalidation.py` owns shared claim-invalidation matching, reason construction, and durable row decoding.
- `invariants.py` owns the pre-commit invariant gate; it is not a runtime mutation policy owner.


## Verification

- Run worldstate claim/invariant/store tests plus `./scripts/architecture-lint --quiet`.
