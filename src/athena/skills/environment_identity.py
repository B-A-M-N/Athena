"""Environment identity for skill applicability evidence.

Split out of :mod:`athena.skills.selector` at a real ownership boundary:
the selector ranks skills; this module states *where* a selection happened.

The fingerprint covers the non-secret operating conditions that actually
change whether a skill applies -- project, environment, available
capabilities, declared dependencies, resource classes, tags, task
properties, the capability-inventory fingerprint, and the **policy revision**.

Including the policy revision matters: the same skill observed under two
different policy revisions is two different observations, and collapsing them
would let reuse evidence written under a permissive policy justify promotion
under a stricter one.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from typing import Any

__all__ = ["environment_fingerprint"]


def environment_fingerprint(context: Mapping[str, Any]) -> str:
    """Hash non-secret operating conditions relevant to skill applicability."""
    workspace = context.get("workspace") or {}
    if not isinstance(workspace, Mapping):
        workspace = {"id": str(workspace)}
    inventory = context.get("effective_inventory")
    payload = {
        "project_id": str(context.get("project_id") or workspace.get("id") or ""),
        "environment": str(context.get("environment") or ""),
        "available_capabilities": sorted(
            str(value) for value in (context.get("available_capabilities") or ())
        ),
        "dependencies": sorted(str(value) for value in (context.get("dependencies") or ())),
        "resource_classes": sorted(str(value) for value in (context.get("resource_classes") or ())),
        "tags": sorted(str(value).casefold() for value in (context.get("tags") or ())),
        "task_properties": {
            str(key): str(value)
            for key, value in (
                context.get("task_properties") or {}
                if isinstance(context.get("task_properties"), Mapping)
                else {}
            ).items()
        },
        "inventory_fingerprint": str(
            inventory.to_record().get("fingerprint") if inventory is not None else ""
        ),
        "policy_revision": str(
            context.get("policy_revision") or getattr(inventory, "policy_revision", "")
        ),
    }
    digest = hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()[:24]
    return f"env_{digest}"
