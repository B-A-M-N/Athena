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
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from collections.abc import Mapping
from typing import Any

from athena.concurrency import run_blocking
from athena.protocol.ids import new_id
from athena.workspace_manifest import copy_ignore, copy_workspace_tree
from athena.causal.checkpoint_restore import (
    ComputationalCheckpointManifest,
    RecoveryState,
    resource_recovery as _resource_recovery,
    restore_snapshot,
    tree_fingerprint as _fingerprint,
    tree_manifest as _tree_manifest,
)

_logger = logging.getLogger(__name__)
_IGNORE_PATTERNS = copy_ignore


class CheckpointConflict(RuntimeError):
    """The target workspace changed since the caller's expected revision."""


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
        revision = str(getattr(ref, "revision", "") or "")
        if not checkpoint_id or not task_id or not digest or not revision:
            return "UNRESOLVED"
        try:
            manifest = self._manager._inspect_sync(checkpoint_id)
        except (FileNotFoundError, KeyError, OSError, ValueError):
            return "UNRESOLVED"
        if not isinstance(manifest, dict):
            return "UNRESOLVED"
        if str(manifest.get("task_id") or "") != task_id:
            return "UNRESOLVED"
        if str(manifest.get("manifest_version") or "") != revision:
            return "STALE"
        manifest_digest = str(manifest.get("manifest_digest") or "")
        if not manifest_digest or digest != manifest_digest:
            return "STALE"
        if checkpoint_evidence_digest(manifest) != manifest_digest:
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
    def __init__(self, root: str) -> None:
        """Create a checkpoint manager with a mandatory durable root.

        ``refs.json`` is the sole canonical ownership ledger (audit item 23:
        finish or remove the disconnected ref-store abstraction).
        """
        if not root:
            raise ValueError("checkpoint manager requires a durable root")
        self._root = Path(root)
        self._refs_path = self._root / "refs.json"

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
        # The evidence digest deliberately excludes descriptive
        # computational_checkpoint state; the payload helper defines the
        # identity contract for proof resolution.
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
        return {
            "orphaned": sorted(orphaned),
            "missing": sorted(missing),
            "matched": sorted(matched),
        }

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
        """Load refs from the sole canonical refs.json authority."""
        try:
            value = json.loads(self._refs_path.read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, TypeError, ValueError):
            return {}
        if not isinstance(value, dict):
            return {}
        return {str(key): dict(record) for key, record in value.items() if isinstance(record, dict)}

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
        manifest["manifest_digest"] = checkpoint_evidence_digest(manifest)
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
        return restore_snapshot(
            self._root,
            checkpoint_id=checkpoint_id,
            workspace_root=workspace_root,
            expected_fingerprint=expected_fingerprint,
        )


def _write_private_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True), encoding="utf-8")
    try:
        path.chmod(0o600)
    except OSError:
        _logger.debug("could not restrict checkpoint manifest permissions: %s", path)


def checkpoint_evidence_payload(manifest: Mapping[str, Any]) -> dict[str, Any]:
    """Return the canonical checkpoint identity payload covered by proof."""
    return {
        "manifest_version": manifest.get("manifest_version"),
        "id": manifest.get("id"),
        "task_id": manifest.get("task_id"),
        "label": manifest.get("label"),
        "file_count": manifest.get("file_count"),
        "file_manifest": manifest.get("file_manifest"),
        "workspace_fingerprint": manifest.get("workspace_fingerprint"),
    }


def checkpoint_evidence_digest(manifest: Mapping[str, Any]) -> str:
    """Deterministic identity digest over the canonical evidence payload."""
    return hashlib.sha256(
        json.dumps(
            checkpoint_evidence_payload(manifest),
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    ).hexdigest()


def _normalize_checkpoint_metadata(metadata: dict) -> dict:
    """Persist reconstructible identities, never live process objects."""
    normalized = dict(metadata)
    normalized.setdefault("checkpoint_kind", "reconstructible_workspace")
    normalized.setdefault("resources", [])
    normalized["resources"] = _resource_recovery(normalized.get("resources"))
    return normalized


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


__all__ = [
    "CheckpointConflict",
    "CheckpointManager",
    "ComputationalCheckpointManifest",
    "RecoveryState",
]
