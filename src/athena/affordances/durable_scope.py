"""Durable ownership rules for a generated capability.

Split out of :class:`~athena.affordances.store.GeneratedCapabilityStore` at
a real ownership boundary: the store owns persistence; this module owns
*whether a record may be persisted at all*.

Two rules are load-bearing, and both are fail-closed:

* **a durable record must name its owner.** A capability with no owner has no
  scope to be visible in, so it is rejected rather than stored unscoped.
* **an existing record cannot be re-homed.** Once a capability belongs to one
  scope, saving it under a different owner is refused -- otherwise a project
  capability could be silently rewritten as a user capability.

The one sanctioned move is **candidate promotion**: a task-scoped candidate
whose task is the recorded owner may be promoted to project or user scope.
That is the only case where scope may change, and it is recognised
explicitly rather than being an escape from the ownership check.
"""

from __future__ import annotations

from typing import Any

__all__ = [
    "DURABLE_SCOPES",
    "is_candidate_promotion",
    "validate_durable_scope",
    "validate_ownership",
]

#: The scopes a generated capability may be persisted under.  Anything else
#: (global, bundled, ...) is not durable.
DURABLE_SCOPES = ("candidate", "project", "user")


def validate_durable_scope(capability: Any, *, owner: str, scope_type: Any) -> None:
    """Refuse a record that cannot be durably owned.

    ``scope_type`` is the ``AffordanceScope`` enum, injected so this module
    does not import the store it guards.
    """
    if capability.scope not in {
        scope_type.CANDIDATE,
        scope_type.PROJECT,
        scope_type.USER,
    }:
        raise ValueError("only candidate/project/user generated capabilities are durable")
    if not owner:
        raise ValueError("durable generated capability requires an owner")
    if capability.scope is scope_type.PROJECT and capability.project_scope not in (
        None,
        owner,
    ):
        raise ValueError("project capability owner does not match project_scope")
    if capability.scope is scope_type.USER and capability.user_scope not in (None, owner):
        raise ValueError("user capability owner does not match user_scope")
    if capability.scope is scope_type.CANDIDATE and capability.task_scope not in (
        None,
        owner,
    ):
        raise ValueError("candidate owner does not match task_scope")


def is_candidate_promotion(
    capability: Any,
    existing: Any,
    *,
    owner: str,
    scope_type: Any,
) -> bool:
    """Whether this save promotes a task candidate into a durable scope."""
    return bool(
        existing is not None
        and existing["scope"] == scope_type.CANDIDATE.value
        and capability.scope in {scope_type.PROJECT, scope_type.USER}
        and str(capability.provenance.get("task_id") or capability.task_scope or "")
        == existing["owner"]
    )


def validate_ownership(
    capability: Any,
    existing: Any,
    *,
    owner: str,
    scope_type: Any,
) -> None:
    """Refuse to re-home a record that another scope owns."""
    promoting = is_candidate_promotion(capability, existing, owner=owner, scope_type=scope_type)
    if (
        existing is not None
        and not (existing["scope"] == capability.scope.value and existing["owner"] == owner)
        and not promoting
    ):
        raise ValueError(f"generated capability {capability.id} is owned by another scope")


def validate_canary_revert(
    canary: Any,
    predecessor: Any,
    predecessor_id: str,
    *,
    owner: str,
    canary_row: Any,
    predecessor_row: Any,
) -> None:
    """Refuse a canary revert that crosses a boundary.

    A revert is an atomic restore of a predecessor over a canary family, so
    every check here is about refusing a rollback that would move authority:

    * both records must belong to the **same scope and owner**, and that owner
      must be the caller -- a rollback may not cross the durable owner
      boundary;
    * only a record actually in ``CANARY`` may be reverted;
    * both records must belong to **one family**, and the predecessor must
      actually be one the canary supersedes. Otherwise a "revert" would
      restore an unrelated capability.
    """
    if (
        canary_row["scope"] != predecessor_row["scope"]
        or canary_row["owner"] != predecessor_row["owner"]
        or canary_row["owner"] != owner
    ):
        raise ValueError("canary rollback is outside the durable owner boundary")
    if canary.get("lifecycle_state") != "CANARY":
        raise ValueError("only a durable CANARY record can be reverted")
    if canary.get("family_id") != predecessor.get("family_id"):
        raise ValueError("canary and predecessor do not belong to one family")
    if predecessor_id not in (canary.get("supersedes") or ()):
        raise ValueError("canary does not declare the requested predecessor")
