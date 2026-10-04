"""Checkpoint snapshot filesystem mechanics.

Split out of :mod:`athena.causal.checkpoint` at a real ownership boundary:
checkpoint.py owns the checkpoint *lifecycle* -- capture scheduling, retention,
reconciliation, and release; this module owns the pure filesystem work of
writing a snapshot to disk and conflict-aware restoring of one.

Restoring is the delicate direction, and three properties are load-bearing:

* a supplied ``expected_fingerprint`` must match before anything is written,
  so a workspace that changed after the decision was made is refused rather
  than silently overwritten;
* every restored path is re-verified against the manifest, so a snapshot
  whose contents drifted from its manifest fails closed;
* paths that were captured are removed when absent from the snapshot, so a
  restore converges the tree instead of merging into it.

Nothing here decides *whether* to restore. That remains with the manager.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from athena.workspace_manifest import tree_paths

__all__ = ["ComputationalCheckpointManifest", "RecoveryState", "restore_snapshot"]


class CheckpointConflict(Exception):
    """A workspace changed after the restore decision was made."""


#: The canonical resource recovery states a checkpoint receipt may declare.
RecoveryState = Literal["reattached", "reconstructed", "lost", "stale", "conflict"]
_RECOVERY_STATES = frozenset({"reattached", "reconstructed", "lost", "stale", "conflict"})

_logger = logging.getLogger(__name__)


def snapshot_tree_paths(root: Path) -> list[Path]:
    """List files and symlinks without traversing symlinked directories."""
    return tree_paths(root)


def tree_manifest(root: Path) -> dict[str, dict[str, object]]:
    entries: dict[str, dict[str, object]] = {}
    for path in snapshot_tree_paths(root):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            entries[rel] = {
                "kind": "symlink",
                "target": os.readlink(path),
                "mode": stat.S_IMODE(path.lstat().st_mode),
            }
            continue
        entries[rel] = {
            "kind": "file",
            "sha256": hash_file(path),
            "size": path.stat().st_size,
            "mode": stat.S_IMODE(path.stat().st_mode),
        }
    return entries


def tree_fingerprint(entries: dict[str, dict[str, object]]) -> str:
    payload = json.dumps(entries, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def manifest_entries(
    manifest: dict,
    snapshot: Path,
) -> dict[str, dict[str, object]]:
    entries = manifest.get("file_manifest")
    if isinstance(entries, dict):
        return {str(rel): dict(value) for rel, value in entries.items()}
    # Backward compatibility for version-1 snapshots. Their integrity is
    # upgraded at restore time by hashing the captured files.
    return {
        str(rel): {
            "kind": "file",
            "sha256": hash_file(safe_join(snapshot, str(rel))),
            "size": safe_join(snapshot, str(rel)).stat().st_size,
            "mode": stat.S_IMODE(safe_join(snapshot, str(rel)).stat().st_mode),
        }
        for rel in manifest.get("files", [])
    }


def verify_snapshot(snapshot: Path, entries: dict[str, dict[str, object]]) -> None:
    for rel, entry in entries.items():
        path = safe_join(snapshot, rel)
        kind = entry.get("kind")
        if kind == "symlink":
            if not path.is_symlink() or os.readlink(path) != entry.get("target"):
                raise ValueError(f"checkpoint symlink integrity failure: {rel}")
        elif kind == "file":
            if not path.is_file() or path.is_symlink():
                raise ValueError(f"checkpoint file missing or invalid: {rel}")
            if hash_file(path) != entry.get("sha256"):
                raise ValueError(f"checkpoint content integrity failure: {rel}")
        else:
            raise ValueError(f"checkpoint entry has unknown kind: {rel}")


def safe_join(root: Path, relative: str) -> Path:
    value = Path(relative)
    if value.is_absolute() or ".." in value.parts:
        raise ValueError(f"unsafe checkpoint path: {relative}")
    root_resolved = root.resolve()
    candidate = (root / value).resolve(strict=False)
    if os.path.commonpath((str(root_resolved), str(candidate))) != str(root_resolved):
        raise ValueError(f"checkpoint path escapes root: {relative}")
    current = root
    for part in value.parts[:-1]:
        current = current / part
        if current.is_symlink():
            raise ValueError(f"checkpoint path traverses symlink: {relative}")
    return candidate


def remove_conflicting_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def resource_recovery(resources: object) -> list[dict[str, object]]:
    if not isinstance(resources, list):
        return []
    result: list[dict[str, object]] = []
    for raw in resources[:256]:
        if not isinstance(raw, dict):
            continue
        name = str(raw.get("name") or raw.get("kind") or "resource")
        requested_state = str(raw.get("state") or raw.get("recovery_state") or "").casefold()
        if requested_state not in _RECOVERY_STATES:
            requested_state = ""
        if raw.get("conflict"):
            state: RecoveryState = "conflict"
        elif raw.get("stale"):
            state = "stale"
        elif requested_state:
            state = requested_state  # type: ignore[assignment]
        elif raw.get("reattachable") and raw.get("identity"):
            state = "reattached"
        elif raw.get("reconstructible") or raw.get("recipe") or raw.get("environment_id"):
            state = "reconstructed"
        else:
            state = "lost"
        item: dict[str, object] = {
            "name": name,
            "state": state,
            "identity": str(raw.get("identity") or ""),
            "recipe": str(raw.get("recipe") or ""),
        }
        # Persist identities and reconstruction receipts, not live handles or
        # opaque credentials. These fields let a resume coordinator tell the
        # task what was reattached, reconstructed, or lost before execution.
        for key in (
            "environment_id",
            "workflow_checkpoint",
            "cwd",
            "environment_fingerprint",
            "storage_state_ref",
            "database_checkpoint_receipt",
            "world_state_revision",
            "receipt",
            "reason",
            "last_seen_revision",
        ):
            value = raw.get(key)
            if value not in (None, ""):
                item[key] = value
        result.append(item)
    return result


def resume_context(
    manifest: dict,
    *,
    resource_recovery: list[dict[str, object]],
    workspace_fingerprint: str,
) -> dict[str, object]:
    metadata = manifest.get("metadata")
    metadata = metadata if isinstance(metadata, dict) else {}
    context: dict[str, object] = {
        "checkpoint_id": manifest.get("id"),
        "task_id": manifest.get("task_id"),
        "checkpoint_kind": metadata.get("checkpoint_kind", "workspace_files"),
        "workspace_fingerprint": workspace_fingerprint,
        "resources": resource_recovery,
    }
    for key in (
        "dependency_environment_id",
        "workflow_checkpoint",
        "cwd",
        "environment_fingerprint",
        "browser_storage_state_ref",
        "database_checkpoint_receipt",
        "world_state_revision",
    ):
        value = metadata.get(key)
        if value not in (None, ""):
            context[key] = value
    return context


def restore_snapshot(
    root: Path,
    *,
    checkpoint_id: str,
    workspace_root: str,
    expected_fingerprint: str | None,
) -> dict:
    manifest_path = root / f"{checkpoint_id}.manifest.json"
    if not manifest_path.is_file():
        raise KeyError(f"Unknown checkpoint: {checkpoint_id}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    snapshot = root / checkpoint_id
    if not snapshot.is_dir():
        raise FileNotFoundError(f"checkpoint data missing: {snapshot}")

    target = Path(workspace_root)
    target.mkdir(parents=True, exist_ok=True)
    target = target.resolve()
    if expected_fingerprint is not None:
        current = tree_fingerprint(tree_manifest(target))
        if current != expected_fingerprint:
            raise CheckpointConflict("workspace changed since checkpoint operation was planned")

    file_manifest = manifest_entries(manifest, snapshot)
    verify_snapshot(snapshot, file_manifest)

    restored = 0
    for rel, entry in sorted(file_manifest.items()):
        src_path = safe_join(snapshot, rel)
        dst_path = safe_join(target, rel)
        remove_conflicting_path(dst_path)
        dst_path.parent.mkdir(parents=True, exist_ok=True)
        if entry["kind"] == "symlink":
            symlink_target = entry.get("target")
            if not isinstance(symlink_target, str):
                raise ValueError(f"checkpoint symlink target is invalid: {rel}")
            os.symlink(symlink_target, dst_path)
        else:
            shutil.copy2(src_path, dst_path)
            try:
                mode = entry.get("mode", 0o600)
                os.chmod(dst_path, int(mode) if isinstance(mode, int) else 0o600)
            except OSError:
                _logger.debug("could not restore mode for %s", dst_path)
        restored += 1

    captured_files = set(file_manifest)
    captured_dirs = {""}
    for rel in captured_files:
        parts = rel.split("/")
        captured_dirs.update("/".join(parts[:i]) for i in range(1, len(parts)))
    removed = 0
    for cur in sorted(tree_paths(target), reverse=True):
        rel = cur.relative_to(target).as_posix()
        parent_rel = rel.rsplit("/", 1)[0] if "/" in rel else ""
        if parent_rel in captured_dirs and rel not in captured_files:
            remove_conflicting_path(cur)
            removed += 1

    workspace_fingerprint = tree_fingerprint(tree_manifest(target))
    recovered = resource_recovery((manifest.get("metadata") or {}).get("resources"))
    computational_checkpoint = manifest.get("computational_checkpoint")
    if not isinstance(computational_checkpoint, dict):
        computational_checkpoint = ComputationalCheckpointManifest.from_metadata(
            manifest.get("metadata"),
            task_id=str(manifest.get("task_id") or "") or None,
            workspace_fingerprint=str(manifest.get("workspace_fingerprint") or "") or None,
        ).to_record()
    summary = {
        "checkpoint_id": checkpoint_id,
        "workspace_root": str(target),
        "restored_files": restored,
        "removed_files": removed,
        "workspace_fingerprint": workspace_fingerprint,
        "resource_recovery": recovered,
        "recovery_outcomes": recovered,
        "computational_checkpoint": computational_checkpoint,
    }
    summary["resume_context"] = resume_context(
        manifest,
        resource_recovery=recovered,
        workspace_fingerprint=workspace_fingerprint,
    )
    _logger.info("restored checkpoint %s: %s", checkpoint_id, summary)
    return summary


@dataclass(frozen=True)
class ComputationalCheckpointManifest:
    """Explicit contract for what a checkpoint can and cannot recover.

    Athena checkpoints are causal workspace snapshots, not VM snapshots. The
    manifest makes that boundary machine-readable so a resume path can rebuild
    runtime sessions and external resources instead of implying live process
    continuity from copied files.
    """

    task_id: str | None = None
    continuation_id: str | None = None
    workspace_fingerprint: str | None = None
    dependency_environment_id: str | None = None
    runtime_session_receipts: tuple[dict[str, object], ...] = ()
    scheduler_checkpoint: dict[str, object] | None = None
    workflow_checkpoint: dict[str, object] | None = None
    browser_storage_state_ref: str | None = None
    database_checkpoint_receipt: object | None = None
    world_state_revision: str | None = None
    kind: str = "workspace_snapshot"
    execution_state: str = "not_serialized"
    runtime_state: str = "reconstructible_only"
    external_resources: tuple[dict[str, object], ...] = ()
    non_restorable_obligations: tuple[str, ...] = ()
    recovery_contract: tuple[str, ...] = (
        "verify_workspace_fingerprint",
        "recreate_runtime_sessions",
        "reacquire_external_resources",
        "mark_unrecoverable_resources_lost",
    )

    @classmethod
    def from_metadata(
        cls,
        metadata: dict | None,
        *,
        task_id: str | None = None,
        workspace_fingerprint: str | None = None,
    ) -> "ComputationalCheckpointManifest":
        payload = metadata or {}
        resources = resource_recovery(payload.get("resources"))
        sessions = payload.get("runtime_session_receipts")
        session_receipts = (
            tuple(dict(item) for item in sessions[:256] if isinstance(item, dict))
            if isinstance(sessions, list)
            else ()
        )
        scheduler = payload.get("scheduler_checkpoint")
        workflow = payload.get("workflow_checkpoint")
        obligations = payload.get("non_restorable_obligations")
        return cls(
            task_id=task_id or optional_string(payload.get("task_id")),
            continuation_id=optional_string(payload.get("continuation_id")),
            workspace_fingerprint=workspace_fingerprint,
            dependency_environment_id=optional_string(payload.get("dependency_environment_id")),
            runtime_session_receipts=session_receipts,
            scheduler_checkpoint=dict(scheduler) if isinstance(scheduler, dict) else None,
            workflow_checkpoint=dict(workflow) if isinstance(workflow, dict) else None,
            browser_storage_state_ref=optional_string(payload.get("browser_storage_state_ref")),
            database_checkpoint_receipt=payload.get("database_checkpoint_receipt"),
            world_state_revision=optional_string(payload.get("world_state_revision")),
            external_resources=tuple(resources),
            non_restorable_obligations=tuple(
                str(item) for item in obligations[:256] if item not in (None, "")
            )
            if isinstance(obligations, list)
            else (),
        )

    def to_record(self) -> dict[str, object]:
        return {
            "task_id": self.task_id,
            "continuation_id": self.continuation_id,
            "workspace_fingerprint": self.workspace_fingerprint,
            "dependency_environment_id": self.dependency_environment_id,
            "runtime_session_receipts": [dict(item) for item in self.runtime_session_receipts],
            "scheduler_checkpoint": self.scheduler_checkpoint,
            "workflow_checkpoint": self.workflow_checkpoint,
            "browser_storage_state_ref": self.browser_storage_state_ref,
            "database_checkpoint_receipt": self.database_checkpoint_receipt,
            "world_state_revision": self.world_state_revision,
            "kind": self.kind,
            "execution_state": self.execution_state,
            "runtime_state": self.runtime_state,
            "external_resources": [dict(item) for item in self.external_resources],
            "recovery_outcomes": [dict(item) for item in self.external_resources],
            "non_restorable_obligations": list(self.non_restorable_obligations),
            "recovery_contract": list(self.recovery_contract),
        }


def optional_string(value: object) -> str | None:
    return str(value) if value not in (None, "") else None


def hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
