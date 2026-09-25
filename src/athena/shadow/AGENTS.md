# Shadow

## Purpose

Own isolated candidate workspaces and commit/discard proof.

## Contract

Shadow branches are explicit, durable, and conflict-aware. A candidate is not
reality until the reality coordinator proves and promotes it. Approval
suspension stores the exact pending request and continuation through the
canonical approval/continuation stores; it never re-authorizes or replays a
kernel task.

`ShadowEngine.dispatcher` is the read-only binding projection for composition
and commit readiness; callers must not inspect the private dispatcher field.

## Verification

Run shadow and reality integrity tests.
