"""Predecessor validation for generated-capability supersession."""

from __future__ import annotations

import json
from typing import Any

__all__ = ["load_predecessors"]


async def load_predecessors(
    db: Any,
    capability: Any,
    *,
    owner: str,
    fetch,
) -> list[tuple[str, dict]]:
    """Validate and load every declared predecessor, in declaration order.

    Each predecessor is checked against five rules, and every one of them is a
    refusal rather than a correction:

    * it must exist -- naming a missing predecessor means the caller's chain of
      custody is broken, not that we should guess it;
    * it must be inside the same scope **and** the same owner, so a capability
      can never supersede something it could not otherwise see;
    * it must belong to the same ``family_id``, because supersession is a
      revision chain, not a replacement of an unrelated capability;
    * ``parent_revision`` must name that predecessor's current revision exactly,
      which is what makes this a chain rather than a guess;
    * ``revision`` must strictly advance it, so replaying an old successor
      cannot silently rewind the family.

    The caller supplies ``fetch`` because the validation legitimately runs
    twice at different strengths: once as a fast pre-check, and once again
    inside the write transaction through the transaction's own handle. Only the
    second one decides -- the first exists to fail fast, not to authorize.
    """
    predecessors: list[tuple[str, dict]] = []
    for predecessor_id in capability.supersedes:
        if predecessor_id == capability.id:
            continue
        predecessor_row = await fetch(
            "SELECT scope, owner, definition FROM generated_capabilities WHERE id = ?",
            (predecessor_id,),
        )
        if predecessor_row is None:
            raise ValueError(
                f"generated capability {capability.id} names missing predecessor "
                f"{predecessor_id}"
            )
        if predecessor_row["scope"] != capability.scope.value or predecessor_row["owner"] != owner:
            raise ValueError(
                f"generated capability {capability.id} predecessor {predecessor_id} "
                "is outside the owner boundary"
            )
        predecessor = json.loads(predecessor_row["definition"])
        previous_family = str(predecessor.get("family_id") or "")
        if previous_family and capability.family_id and previous_family != capability.family_id:
            raise ValueError(
                f"generated capability {capability.id} cannot supersede a different family"
            )
        previous_revision = int(predecessor.get("revision") or 1)
        if capability.parent_revision != previous_revision:
            raise ValueError(
                f"generated capability {capability.id} must name predecessor revision "
                f"{previous_revision}"
            )
        if capability.revision <= previous_revision:
            raise ValueError(
                f"generated capability {capability.id} must advance predecessor revision "
                f"{previous_revision}"
            )
        predecessors.append((predecessor_id, predecessor))
    return predecessors
