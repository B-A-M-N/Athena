# Causal

## Purpose

Fork tasks and manage checkpoint/reconstruction boundaries.

## Contract

Causal operations preserve event prefixes and workspace evidence. Checkpoints
are workspace snapshots, not claims of live process continuity. Event/message
boundaries use durable session-message watermarks, and session/transcript fork
construction is atomic at the state persistence boundary.

## Verification

Run fork, checkpoint, and recovery tests.
