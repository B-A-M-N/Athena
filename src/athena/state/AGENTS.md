# Durable State

## Purpose

State owns durable repositories, transactions, event history, and persistence
truth.

## Ownership

State records and retrieves facts. It does not make product decisions, reason,
authorize, invoke providers, or execute processes.

## Local Contracts

- Database access stays inside state repositories.
- Transactions and event ordering must remain explicit and crash-safe.
- A stable event ID is an idempotency key. Exact canonical replay is dropped;
  any semantic identity difference is a typed conflict, never silent reuse.
- Shared async/blocking helpers belong below state, not in execution-specific modules.
- Schema changes require forward/backward compatibility review and migration evidence.
- Session and transcript reconstruction mutations that belong to one durable
  boundary are committed in one state transaction; causal orchestration does
  not split them into separately recoverable authorities.

## Work Guidance

Keep repositories narrow and use protocol codecs rather than importing kernel
or interface internals.

## Verification

Run state, task, migration, and crash/recovery tests.

## Child DOX Index

| Path | Purpose |
|------|---------|
| `migrations/` | Crash-safe schema evolution |
| `context_digests.py` | Persist and retrieve neutral context-digest records |
| `model_response_reconciliation.py` | Legacy inference-receipt migration guards and provider-cost normalization subordinate to `ModelResponseStore`. |
- `block_codec.py` owns the durable `ContentBlock` JSON codec (serialize,
  deserialize, provenance, candidate, and text extraction). Serialization is total:
  an unrecognised block degrades to its own type rather than raising, so a newer
  writer cannot make an older reader unable to load a transcript. `sessions.py`
  keeps compatibility aliases for the historical private names.
- `context_window.py` owns bounded transcript windows around an anchor. Messages are
  positioned by `rowid`, not timestamp or id, because two messages can share a
  timestamp; "before" rows are reversed so the caller gets transcript order.
  A hit with no rowid falls back to recent messages rather than guessing.
- `message_search.py` owns the read-only FTS query. Scope is closed -- session ids
  or a principal filter, never cross-principal or unbounded-global -- and free text
  is reduced to quoted barewords so `NEAR`, quotes, and column filters cannot reach
  the parser as syntax.
