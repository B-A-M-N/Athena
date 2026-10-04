# Causal

## Purpose

Fork tasks and manage checkpoint/reconstruction boundaries.

## Contract

Causal operations preserve event prefixes and workspace evidence. Checkpoints
are workspace snapshots, not claims of live process continuity. Event/message
boundaries use durable session-message watermarks, and session/transcript fork
construction is atomic at the state persistence boundary.

## Ownership

- `checkpoint.py` owns the checkpoint lifecycle: capture scheduling, retention,
  reconciliation, and release.
- `checkpoint_restore.py` owns snapshot filesystem mechanics -- writing a
  snapshot and conflict-aware restoring of one. It fails closed on a supplied
  fingerprint mismatch and never decides *whether* to restore.

## Verification

Run fork, checkpoint, and recovery tests.
- `fork_prefix.py` materializes a session holding only the messages at the causal
  boundary. The event timestamp is the conservative join key, creation plus
  transcript copy is one atomic state transaction, and every cloned message
  records its source so a reconstruction can be audited.
