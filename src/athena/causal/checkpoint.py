"""Integrity-checked workspace checkpoints.

Checkpoints are workspace-file snapshots, not process or VM checkpoints. The
snapshot is immutable after capture and restore is conflict-aware: callers may
provide the workspace fingerprint they observed when deciding to restore, and
Athena will refuse to overwrite a concurrent change.
"""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Literal

from athena.concurrency import run_blocking
from athena.protocol.ids import new_id
from athena.workspace_manifest import copy_ignore, copy_workspace_tree, tree_paths

_logger = logging.getLogger(__name__)
_IGNORE_PATTERNS = copy_ignore


class CheckpointConflict(RuntimeError):
    """The target workspace changed since the caller's expected revision."""


RecoveryState = Literal["reattached", "reconstructed", "lost", "stale", "conflict"]
_RECOVERY_STATES = frozenset({"reattached", "reconstructed", "lost", "stale", "conflict"})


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
        resources = _resource_recovery(payload.get("resources"))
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
            task_id=task_id or _optional_string(payload.get("task_id")),
            continuation_id=_optional_string(payload.get("continuation_id")),
            workspace_fingerprint=workspace_fingerprint,
            dependency_environment_id=_optional_string(payload.get("dependency_environment_id")),
            runtime_session_receipts=session_receipts,
            scheduler_checkpoint=dict(scheduler) if isinstance(scheduler, dict) else None,
            workflow_checkpoint=dict(workflow) if isinstance(workflow, dict) else None,
            browser_storage_state_ref=_optional_string(payload.get("browser_storage_state_ref")),
            database_checkpoint_receipt=payload.get("database_checkpoint_receipt"),
            world_state_revision=_optional_string(payload.get("world_state_revision")),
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


class CheckpointEvidenceResolution:
    """Resolve WorkGraph evidence refs against actual checkpoint manifests.

    A serialized ``verification_status`` is diagnostic material only.  This
    port re-reads the immutable checkpoint manifest and requires the
    service-issued ``verification_receipt`` metadata, checkpoint id, and task
    ownership to agree before returning VERIFIED.
    """

    def __init__(self, manager: "CheckpointManager") -> None:
        self._manager = manager

    def resolve(self, ref: Any) -> str:
        if str(getattr(ref, "source_kind", "") or "") != "verification_receipt":
            return "UNKNOWN"
        checkpoint_id = str(getattr(ref, "source_id", "") or "")
        task_id = str(getattr(ref, "task_id", "") or "")
        digest = str(getattr(ref, "digest", "") or "")
        if not checkpoint_id or not task_id:
            return "UNRESOLVED"
        try:
            manifest = self._manager._inspect_sync(checkpoint_id)
        except (FileNotFoundError, OSError, ValueError):
            return "UNRESOLVED"
        if not isinstance(manifest, dict):
            return "UNRESOLVED"
        if str(manifest.get("task_id") or "") != task_id:
            return "UNRESOLVED"
        if digest and str(manifest.get("digest") or "") != digest:
            return "STALE"
        metadata = manifest.get("metadata")
        if not isinstance(metadata, dict):
            return "UNRESOLVED"
        if str(metadata.get("kind") or "") != "verified_work_milestone":
            return "UNRESOLVED"
        if str(metadata.get("task_id") or "") != task_id:
            return "UNRESOLVED"
        return "VERIFIED"


class CheckpointManager:
    def __init__(self, root: str, ref_store: Any | None = None) -> None:
        """Create a checkpoint manager with a mandatory durable root.

        ``ref_store`` is an optional durable checkpoint-ref port; when absent,
        refs.json under the root remains the ownership authority. Ephemeral
        test roots are explicit constructor arguments, not a default.
        """
        if not root:
            raise ValueError("checkpoint manager requires a durable root")
        self._root = Path(root)
        self._refs_path = self._root / "refs.json"
        self._ref_store = ref_store
        self._loaded_refs: dict[str, dict] | None = None

    @property
    def root(self) -> str:
        return str(self._root)

    async def capture(
        self,
        *,
        task_id: str,
        workspace_root: str,
        label: str,
        metadata: dict | None = None,
    ) -> dict:
        """Capture a content-addressed file manifest off the event loop."""
        metadata_payload = None
        if metadata is not None:
            if not isinstance(metadata, dict):
                raise TypeError("checkpoint metadata must be an object")
            metadata = _normalize_checkpoint_metadata(metadata)
            metadata_payload = base64.b64encode(
                json.dumps(metadata, sort_keys=True).encode("utf-8")
            ).decode("ascii")
        manifest = await run_checkpoint_worker(
            "capture",
            root=str(self._root),
            task_id=task_id,
            workspace_root=workspace_root,
            label=label,
            metadata_base64=metadata_payload,
        )
        manifest["computational_checkpoint"] = ComputationalCheckpointManifest.from_metadata(
            metadata,
            task_id=task_id,
            workspace_fingerprint=str(manifest.get("workspace_fingerprint") or ""),
        ).to_record()
        _write_private_json(
            self._root / f"{manifest['id']}.manifest.json",
            manifest,
        )
        self._register(manifest, owner=task_id)
        return manifest

    @staticmethod
    def classify_resources(metadata: dict | None) -> list[dict[str, object]]:
        """Classify resources for resume without pretending to serialize them."""
        return _resource_recovery((metadata or {}).get("resources"))

    async def inspect(self, checkpoint_id: str) -> dict:
        """Read an immutable checkpoint manifest, including semantic state."""
        return await run_checkpoint_worker(
            "inspect",
            root=str(self._root),
            checkpoint_id=checkpoint_id,
            workspace_root=str(self._root),
        )

    def retain(self, checkpoint_id: str, *, owner: str) -> None:
        """Add a durable owner reference to an existing checkpoint."""
        refs = self._load_refs()
        record = refs.setdefault(checkpoint_id, {"refcount": 0, "owners": []})
        owners = set(str(item) for item in record.get("owners") or ())
        if owner not in owners:
            owners.add(owner)
            record["refcount"] = int(record.get("refcount") or 0) + 1
        record["owners"] = sorted(owners)
        record["last_used_at"] = datetime.now(timezone.utc).isoformat()
        self._persist_refs(refs)

    def mark_terminal(self, checkpoint_id: str, *, state: str) -> None:
        """Record the terminal owner state before a checkpoint is released."""
        refs = self._load_refs()
        record = refs.get(checkpoint_id)
        if record is None:
            return
        record["terminal_state"] = str(state)
        record["last_used_at"] = datetime.now(timezone.utc).isoformat()
        self._persist_refs(refs)

    async def gc_terminal(self) -> int:
        """Remove orphaned terminal snapshots with no durable owners."""
        refs = self._load_refs()
        removed = 0
        for checkpoint_id, record in list(refs.items()):
            if int(record.get("refcount") or 0) != 0:
                continue
            if not record.get("terminal_state"):
                continue
            await run_checkpoint_worker(
                "delete",
                root=str(self._root),
                checkpoint_id=checkpoint_id,
                workspace_root=str(self._root),
            )
            refs.pop(checkpoint_id, None)
            removed += 1
        if removed:
            self._persist_refs(refs)
        return removed


    async def reconcile(self) -> dict[str, list[str]]:
        """Classify ledger→files and files→ledger state deterministically.

        Returns {"orphaned": [...], "missing": [...], "matched": [...]}.
        - orphaned: snapshot exists on disk but has no durable ref record
        - missing: ref record exists but the snapshot/manifest is absent
        - matched: ref record and snapshot both present
        """
        refs = self._load_refs()
        orphaned: list[str] = []
        missing: list[str] = []
        matched: list[str] = []
        known = set(refs)
        # Files → ledger: snapshots present without a ref record.
        if self._root.is_dir():
            for path in self._root.iterdir():
                if not path.is_dir():
                    continue
                checkpoint_id = path.name
                if checkpoint_id in known:
                    continue
                orphaned.append(checkpoint_id)
        # Ledger → files: ref records without a snapshot.
        for checkpoint_id, record in refs.items():
            manifest = self._root / f"{checkpoint_id}.manifest.json"
            snapshot = self._root / checkpoint_id
            if manifest.is_file() and snapshot.is_dir():
                matched.append(checkpoint_id)
            else:
                missing.append(checkpoint_id)
        return {"orphaned": sorted(orphaned), "missing": sorted(missing), "matched": sorted(matched)}

    async def release(self, checkpoint_id: str, *, owner: str) -> bool:
        """Release one owner and garbage-collect an unreferenced snapshot."""
        refs = self._load_refs()
        record = refs.get(checkpoint_id)
        if record is None:
            return False
        owners = set(str(item) for item in record.get("owners") or ())
        if owner not in owners:
            return False
        owners.remove(owner)
        record["owners"] = sorted(owners)
        record["refcount"] = len(owners)
        removed = False
        if not owners:
            # Publish the zero-owner terminal state before deleting data.  If
            # the process stops during deletion, startup GC can safely retry
            # the exact snapshot instead of retaining an impossible owner
            # record or losing the cleanup intent.
            record["terminal_state"] = record.get("terminal_state") or "RELEASED"
            record["last_used_at"] = datetime.now(timezone.utc).isoformat()
            self._persist_refs(refs)
            # Keep deletion on the same short-lived worker boundary as
            # capture/fingerprint/restore. A blocked filesystem thread must
            # never pin Athena's completion or recovery event loop.
            await run_checkpoint_worker(
                "delete",
                root=str(self._root),
                checkpoint_id=checkpoint_id,
                workspace_root=str(self._root),
            )
            refs.pop(checkpoint_id, None)
            removed = True
        self._persist_refs(refs)
        return removed

    def _register(self, manifest: dict, *, owner: str) -> None:
        checkpoint_id = str(manifest["id"])
        refs = self._load_refs()
        refs[checkpoint_id] = {
            "refcount": 1,
            "owners": [owner],
            "created_at": manifest.get("timestamp"),
            "last_used_at": datetime.now(timezone.utc).isoformat(),
            "terminal_state": None,
        }
        self._persist_refs(refs)

    def _load_refs(self) -> dict[str, dict]:
        """Load refs from the durable store when present, else refs.json."""
        if self._ref_store is not None and self._loaded_refs is not None:
            return self._loaded_refs
        try:
            value = json.loads(self._refs_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, TypeError, ValueError):
            return {}
        if not isinstance(value, dict):
            return {}
        return {str(key): dict(record) for key, record in value.items() if isinstance(record, dict)}

    async def load_refs_durable(self) -> dict[str, dict]:
        """Load refs through the durable store when injected."""
        if self._ref_store is None:
            return self._load_refs()
        if self._loaded_refs is None:
            self._loaded_refs = await self._ref_store.load()
        return self._loaded_refs

    async def persist_refs_durable(self, refs: dict[str, dict]) -> None:
        """Persist refs through the durable store when injected."""
        if self._ref_store is not None:
            for checkpoint_id, record in refs.items():
                await self._ref_store.upsert(str(checkpoint_id), dict(record))
            self._loaded_refs = dict(refs)
            return
        self._persist_refs(refs)

    async def delete_ref_durable(self, checkpoint_id: str) -> None:
        """Remove a ref record through the durable store when injected."""
        if self._ref_store is not None:
            await self._ref_store.delete(checkpoint_id)
            if self._loaded_refs is not None:
                self._loaded_refs.pop(checkpoint_id, None)
            return
        refs = self._load_refs()
        refs.pop(checkpoint_id, None)
        self._persist_refs(refs)

    def _persist_refs(self, refs: dict[str, dict]) -> None:
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self._refs_path.with_suffix(".tmp")
        with tmp.open("w", encoding="utf-8") as handle:
            json.dump(refs, handle, sort_keys=True)
            handle.flush()
            os.fsync(handle.fileno())
        try:
            tmp.chmod(0o600)
        except OSError:
            _logger.debug("could not restrict checkpoint ref permissions")
        os.replace(tmp, self._refs_path)
        try:
            directory_fd = os.open(self._root, os.O_DIRECTORY)
        except (AttributeError, OSError):
            return
        try:
            os.fsync(directory_fd)
        finally:
            os.close(directory_fd)

    def _remove_checkpoint(self, checkpoint_id: str) -> None:
        if not checkpoint_id or "/" in checkpoint_id or "\\" in checkpoint_id:
            raise ValueError(f"unsafe checkpoint id: {checkpoint_id}")
        try:
            shutil.rmtree(self._root / checkpoint_id, ignore_errors=False)
        except FileNotFoundError:
            # Cleanup is idempotent across a crash between deleting the
            # snapshot and persisting refs.json.
            pass
        self._remove_file(self._root / f"{checkpoint_id}.manifest.json")

    @staticmethod
    def _remove_file(path: Path) -> None:
        try:
            path.unlink()
        except FileNotFoundError:
            pass

    def _capture_sync(
        self,
        *,
        task_id: str,
        workspace_root: str,
        label: str,
        metadata: dict | None = None,
    ) -> dict:
        src = Path(workspace_root)
        if not src.is_dir():
            raise NotADirectoryError(f"workspace root does not exist: {workspace_root}")

        checkpoint_id = new_id("ckpt")
        self._root.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._root.chmod(0o700)
        dest = self._root / checkpoint_id
        copy_workspace_tree(
            src,
            dest,
            ignore=_IGNORE_PATTERNS,
            dirs_exist_ok=False,
        )
        dest.chmod(0o700)
        file_manifest = _tree_manifest(dest)
        manifest = {
            "manifest_version": 2,
            "id": checkpoint_id,
            "task_id": task_id,
            "label": label,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "file_count": len(file_manifest),
            # Keep the old list for callers that only need display output.
            "files": sorted(file_manifest),
            "file_manifest": file_manifest,
            "workspace_fingerprint": _fingerprint(file_manifest),
        }
        if metadata is not None:
            manifest["metadata"] = dict(metadata)
        manifest_path = self._root / f"{checkpoint_id}.manifest.json"
        _write_private_json(manifest_path, manifest)
        _logger.info("captured checkpoint %s (%d files)", checkpoint_id, len(file_manifest))
        return manifest

    def _inspect_sync(self, checkpoint_id: str) -> dict:
        if not checkpoint_id or "/" in checkpoint_id or "\\" in checkpoint_id:
            raise ValueError(f"unsafe checkpoint id: {checkpoint_id}")
        manifest_path = self._root / f"{checkpoint_id}.manifest.json"
        if not manifest_path.is_file():
            raise KeyError(f"Unknown checkpoint: {checkpoint_id}")
        value = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(value, dict):
            raise ValueError("checkpoint manifest must be an object")
        return value

    async def fingerprint(self, workspace_root: str) -> str:
        """Return the current revision fingerprint used for conflict checks."""
        result = await run_checkpoint_worker(
            "fingerprint",
            root=str(self._root),
            workspace_root=workspace_root,
        )
        return str(result["fingerprint"])

    def _fingerprint_sync(self, workspace_root: str) -> str:
        root = Path(workspace_root)
        if not root.is_dir():
            raise NotADirectoryError(f"workspace root does not exist: {workspace_root}")
        return _fingerprint(_tree_manifest(root))

    async def restore(
        self,
        checkpoint_id: str,
        workspace_root: str,
        *,
        expected_fingerprint: str | None = None,
    ) -> dict:
        """Restore a snapshot after integrity and concurrent-change checks."""
        return await run_checkpoint_worker(
            "restore",
            root=str(self._root),
            checkpoint_id=checkpoint_id,
            workspace_root=workspace_root,
            expected_fingerprint=expected_fingerprint,
        )

    async def materialize(self, checkpoint_id: str, workspace_root: str) -> dict:
        """Restore a checkpoint into a fresh independent workspace.

        This is the causal-fork boundary. It intentionally has no expected
        fingerprint because the destination is new; ordinary restore keeps
        the conflict check and mutation-ledger path in ``WorkspaceCapability``.
        """
        return await self.restore(checkpoint_id, workspace_root)

    def _restore_sync(
        self,
        *,
        checkpoint_id: str,
        workspace_root: str,
        expected_fingerprint: str | None,
    ) -> dict:
        manifest_path = self._root / f"{checkpoint_id}.manifest.json"
        if not manifest_path.is_file():
            raise KeyError(f"Unknown checkpoint: {checkpoint_id}")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        snapshot = self._root / checkpoint_id
        if not snapshot.is_dir():
            raise FileNotFoundError(f"checkpoint data missing: {snapshot}")

        target = Path(workspace_root)
        target.mkdir(parents=True, exist_ok=True)
        target = target.resolve()
        if expected_fingerprint is not None:
            current = _fingerprint(_tree_manifest(target))
            if current != expected_fingerprint:
                raise CheckpointConflict("workspace changed since checkpoint operation was planned")

        file_manifest = _manifest_entries(manifest, snapshot)
        _verify_snapshot(snapshot, file_manifest)

        restored = 0
        for rel, entry in sorted(file_manifest.items()):
            src_path = _safe_join(snapshot, rel)
            dst_path = _safe_join(target, rel)
            _remove_conflicting_path(dst_path)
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
        for cur in sorted(_tree_paths(target), reverse=True):
            rel = cur.relative_to(target).as_posix()
            parent_rel = rel.rsplit("/", 1)[0] if "/" in rel else ""
            if parent_rel in captured_dirs and rel not in captured_files:
                _remove_conflicting_path(cur)
                removed += 1

        workspace_fingerprint = _fingerprint(_tree_manifest(target))
        resource_recovery = _resource_recovery((manifest.get("metadata") or {}).get("resources"))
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
            "resource_recovery": resource_recovery,
            "recovery_outcomes": resource_recovery,
            "computational_checkpoint": computational_checkpoint,
        }
        summary["resume_context"] = _resume_context(
            manifest,
            resource_recovery=resource_recovery,
            workspace_fingerprint=workspace_fingerprint,
        )
        _logger.info("restored checkpoint %s: %s", checkpoint_id, summary)
        return summary


def _tree_paths(root: Path) -> list[Path]:
    """List files and symlinks without traversing symlinked directories."""
    return tree_paths(root)


def _tree_manifest(root: Path) -> dict[str, dict[str, object]]:
    entries: dict[str, dict[str, object]] = {}
    for path in _tree_paths(root):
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
            "sha256": _hash_file(path),
            "size": path.stat().st_size,
            "mode": stat.S_IMODE(path.stat().st_mode),
        }
    return entries


def _hash_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _fingerprint(entries: dict[str, dict[str, object]]) -> str:
    payload = json.dumps(entries, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _manifest_entries(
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
            "sha256": _hash_file(_safe_join(snapshot, str(rel))),
            "size": _safe_join(snapshot, str(rel)).stat().st_size,
            "mode": stat.S_IMODE(_safe_join(snapshot, str(rel)).stat().st_mode),
        }
        for rel in manifest.get("files", [])
    }


def _verify_snapshot(snapshot: Path, entries: dict[str, dict[str, object]]) -> None:
    for rel, entry in entries.items():
        path = _safe_join(snapshot, rel)
        kind = entry.get("kind")
        if kind == "symlink":
            if not path.is_symlink() or os.readlink(path) != entry.get("target"):
                raise ValueError(f"checkpoint symlink integrity failure: {rel}")
        elif kind == "file":
            if not path.is_file() or path.is_symlink():
                raise ValueError(f"checkpoint file missing or invalid: {rel}")
            if _hash_file(path) != entry.get("sha256"):
                raise ValueError(f"checkpoint content integrity failure: {rel}")
        else:
            raise ValueError(f"checkpoint entry has unknown kind: {rel}")


def _safe_join(root: Path, relative: str) -> Path:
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


def _remove_conflicting_path(path: Path) -> None:
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def _write_private_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        _logger.debug("could not restrict checkpoint manifest permissions: %s", path)


def _normalize_checkpoint_metadata(metadata: dict) -> dict:
    """Persist reconstructible identities, never live process objects."""
    normalized = dict(metadata)
    normalized.setdefault("checkpoint_kind", "reconstructible_workspace")
    normalized.setdefault("resources", [])
    normalized["resources"] = _resource_recovery(normalized.get("resources"))
    return normalized


def _resource_recovery(resources: object) -> list[dict[str, object]]:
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


def _optional_string(value: object) -> str | None:
    return str(value) if value not in (None, "") else None


def _resume_context(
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


async def run_checkpoint_worker(operation: str, **kwargs) -> dict:
    """Run blocking checkpoint I/O in a short-lived child process.

    The service event loop must not perform copytree/rglob/hash work itself.
    A child process also avoids coupling checkpoint latency to asyncio's
    process-global default thread executor.
    """
    command = [sys.executable, "-m", "athena.causal.checkpoint_worker", operation]
    for key, value in kwargs.items():
        if value is None:
            continue
        command.extend((f"--{key.replace('_', '-')}", str(value)))

    def _run_worker_process() -> subprocess.CompletedProcess[bytes]:
        # Wait directly on the child from an owned thread.  asyncio subprocess
        # transports depend on an event-loop child watcher; on constrained
        # hosts it can miss exit notifications and leave a completed worker
        # pending forever.  ``subprocess.run`` uses waitpid, which has no such
        # dependency.
        return subprocess.run(  # noqa: S603 - fixed owned module command # architecture-lint: allow subprocess-outside-approved-backends reason=owned checkpoint worker; architecture-exception: checkpoint-worker
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
        )

    process = await run_blocking(_run_worker_process)
    stdout, stderr = process.stdout, process.stderr
    try:
        payload = json.loads(stdout.decode("utf-8")) if stdout else {}
    except json.JSONDecodeError as exc:
        raise RuntimeError(
            f"checkpoint worker returned invalid output: {stderr.decode(errors='replace')}"
        ) from exc
    if process.returncode:
        message = str(payload.get("error") or stderr.decode(errors="replace"))
        error_type = str(payload.get("error_type") or "RuntimeError")
        error = {
            "KeyError": KeyError,
            "FileNotFoundError": FileNotFoundError,
            "NotADirectoryError": NotADirectoryError,
            "ValueError": ValueError,
            "CheckpointConflict": CheckpointConflict,
        }.get(error_type, RuntimeError)
        raise error(message)
    if not isinstance(payload, dict):
        raise TypeError("checkpoint worker returned a non-object result")
    return payload



    async def reconcile(self) -> dict[str, list[str]]:
        """Classify ledger→files and files→ledger state deterministically.

        Returns {"orphaned": [...], "missing": [...], "matched": [...]}.
        - orphaned: snapshot exists on disk but has no durable ref record
        - missing: ref record exists but the snapshot/manifest is absent
        - matched: ref record and snapshot both present
        """
        refs = self._load_refs()
        orphaned: list[str] = []
        missing: list[str] = []
        matched: list[str] = []
        known = set(refs)
        # Files → ledger: snapshots present without a ref record.
        if self._root.is_dir():
            for path in self._root.iterdir():
                if not path.is_dir():
                    continue
                checkpoint_id = path.name
                if checkpoint_id in known:
                    continue
                orphaned.append(checkpoint_id)
        # Ledger → files: ref records without a snapshot.
        for checkpoint_id, record in refs.items():
            manifest = self._root / f"{checkpoint_id}.manifest.json"
            snapshot = self._root / checkpoint_id
            if manifest.is_file() and snapshot.is_dir():
                matched.append(checkpoint_id)
            else:
                missing.append(checkpoint_id)
        return {"orphaned": sorted(orphaned), "missing": sorted(missing), "matched": sorted(matched)}

__all__ = ["CheckpointConflict", "CheckpointManager", "ComputationalCheckpointManifest"]
