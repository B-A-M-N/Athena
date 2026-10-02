"""Neutral dependency-change builders for service watchers."""

from __future__ import annotations

from athena.worldstate.dependencies import ClaimStatus, DependencyChange, DependencyKind
from athena.worldstate.invalidation import invalidation_reason

__all__ = ["invalidate_watch_claims", "path_dependency_changes"]


def path_dependency_changes(paths) -> list[DependencyChange]:
    """Build typed workspace-path changes from raw path strings."""
    return [DependencyChange(DependencyKind.WORKSPACE_PATH, str(path)) for path in paths]


async def invalidate_watch_claims(
    ports,
    payload,
    *,
    logger,
) -> None:
    """Resolve watch changes and invalidate durable/ephemeral claim registries."""
    import os

    raw_changes = payload.get("changes")
    changes = (
        [str(item).removesuffix(" (removed)") for item in raw_changes if str(item)]
        if isinstance(raw_changes, list)
        else []
    )
    if payload.get("kind") == "process":
        changes = ["*"]
    if not changes:
        return
    root = os.path.realpath(str(payload.get("root") or ""))
    default_workspace = ports.default_workspace
    workspace_root = os.path.realpath(str(getattr(default_workspace, "root", "")))
    if root and workspace_root and root != workspace_root:
        if root.startswith(workspace_root + os.sep):
            prefix = os.path.relpath(root, workspace_root)
            changes = [os.path.join(prefix, path) for path in changes]
        else:
            return
    dependency_changes = path_dependency_changes(changes)
    store = ports.world_state_store
    flipped_ids: set[str] = set()
    if store is not None:
        try:
            # One durable global authority for the watch event.  Projections
            # are only views of the returned durable truth.
            method = getattr(store, "invalidate_all_tasks_dependencies", None)
            if callable(method):
                flipped_ids = set(await method(dependency_changes))
            else:
                flipped_ids = set(await store.invalidate_for_paths(None, changes))
        except Exception as exc:
            logger.warning("durable watch invalidation failed: %s", exc)
            return
    elif not flipped_ids:
        # Ephemeral/test registries have no durable authority to consult.
        pass
    for world_state in list((ports.world_states or {}).values()):
        claims = world_state.claims
        if getattr(claims, "_store", None) is None:
            claims.invalidate_for_paths(changes)
            continue
        reason = invalidation_reason(
            dependency_changes,
            mutation_id=None,
            mutation_sequence=None,
            mutation_event_sequence=None,
        )
        for claim in claims._claims.values():
            if claim.id in flipped_ids and claim.status == ClaimStatus.VERIFIED:
                claim.status = ClaimStatus.STALE
                claim.invalidated_by.append(reason)
    index_coordinator = ports.project_index_coordinator
    if index_coordinator is not None:
        absolute_changes = [
            os.path.join(root or workspace_root, path) if path != "*" else (root or workspace_root)
            for path in changes
        ]
        index_coordinator.mark_stale_for_paths(absolute_changes)
