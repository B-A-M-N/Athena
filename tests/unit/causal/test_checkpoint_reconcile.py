"""Checkpoint reconciliation classification (item 3 remaining)."""

from __future__ import annotations

import json


from athena.causal.checkpoint import CheckpointManager


def _make_snapshot(root, checkpoint_id: str) -> None:
    (root / checkpoint_id).mkdir(parents=True)
    manifest = {"id": checkpoint_id, "task_id": "task_1"}
    (root / f"{checkpoint_id}.manifest.json").write_text(json.dumps(manifest))


async def test_classifies_orphaned_missing_matched(tmp_path):
    root = tmp_path / "checkpoints"
    root.mkdir()
    manager = CheckpointManager(str(root))
    # Matched: ref + snapshot
    _make_snapshot(root, "ckpt_ok")
    manager._persist_refs(
        {"ckpt_ok": {"refcount": 1, "owners": ["task_1"], "terminal_state": None}}
    )
    # Orphaned: snapshot but no ref
    _make_snapshot(root, "ckpt_orphan")
    # Missing: ref but no snapshot
    manager._persist_refs(
        {
            "ckpt_ok": {"refcount": 1, "owners": ["task_1"], "terminal_state": None},
            "ckpt_missing": {"refcount": 1, "owners": ["task_1"], "terminal_state": None},
        }
    )
    result = await manager.reconcile()
    assert result["orphaned"] == ["ckpt_orphan"]
    assert result["missing"] == ["ckpt_missing"]
    assert result["matched"] == ["ckpt_ok"]


async def test_empty_root_reports_empty(tmp_path):
    root = tmp_path / "empty"
    root.mkdir()
    manager = CheckpointManager(str(root))
    result = await manager.reconcile()
    assert result == {"orphaned": [], "missing": [], "matched": []}
