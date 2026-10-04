"""Typed claim invalidation helpers shared by the durable world-state store."""

from __future__ import annotations

import json

from datetime import UTC, datetime

from athena.worldstate.dependencies import (
    DependencyChange,
    DependencyKind,
    DependencyRef,
    dependency_matches,
)

_SAVE_CLAIM_SQL = (
    "INSERT INTO claims(id, task_id, text, status, evidence, depends_on_paths, created_at)"
    " VALUES (?, ?, ?, ?, ?, ?, ?)"
    " ON CONFLICT(id) DO UPDATE SET text=excluded.text, status=excluded.status,"
    " evidence=excluded.evidence, depends_on_paths=excluded.depends_on_paths"
)


__all__ = [
    "claim_matches_changes",
    "decode_claim_row",
    "invalidation_reason",
    "paths_overlap",
]


def claim_matches_changes(decoded_refs: list, changes: list[DependencyChange]) -> bool:
    """Whether one claim's decoded dependency refs match the observed changes.

    An unscoped claim (no typed dependencies) depends on the whole workspace:
    any workspace-path change invalidates it conservatively.
    """
    refs: list[DependencyRef] = []
    for item in decoded_refs:
        if isinstance(item, dict):
            try:
                refs.append(DependencyRef.from_record(item))
            except (TypeError, ValueError):
                continue
        else:
            refs.append(DependencyRef.workspace_path(str(item)))
    if not refs and any(
        str(getattr(getattr(change, "kind", None), "value", getattr(change, "kind", "")))
        == "workspace_path"
        for change in changes
    ):
        return True
    return any(dependency_matches(ref, change) for ref in refs for change in changes)


def invalidation_reason(changes, *, mutation_id, mutation_sequence, mutation_event_sequence):
    """Build the forensic reason record for one invalidation."""
    path_refs = sorted(
        {
            str(getattr(change, "reference", ""))
            for change in changes
            if str(getattr(getattr(change, "kind", None), "value", getattr(change, "kind", "")))
            == "workspace_path"
        }
    )
    reason: dict[str, object] = {
        "dependencies": [
            {
                "kind": str(
                    getattr(getattr(change, "kind", None), "value", getattr(change, "kind", ""))
                ),
                "reference": str(getattr(change, "reference", "")),
            }
            for change in changes
        ],
    }
    if path_refs:
        reason["paths"] = path_refs
    if mutation_id is not None:
        reason["mutation_id"] = mutation_id
    if mutation_sequence is not None:
        reason["mutation_sequence"] = mutation_sequence
    if mutation_event_sequence is not None:
        reason["mutation_event_sequence"] = mutation_event_sequence
    return reason


def paths_overlap(patterns: tuple, path: str) -> bool:
    """Whether one path matches a claim's declared dependency patterns."""
    if not patterns:
        return True  # unscoped claim depends on the whole workspace
    for pat in patterns:
        if isinstance(pat, dict):
            if str(pat.get("kind") or "") != "workspace_path":
                continue
            pat = str(pat.get("reference") or "")
        if not pat or pat == "*":
            return True
        if path == pat or path.startswith(pat.rstrip("/") + "/"):
            return True
    return False


def decode_claim_row(row: dict, invalidations) -> dict:
    """Decode one durable claim row into the registry projection shape.

    The durable envelope holds typed ref records, so the compatibility
    ``depends_on_paths`` projection is derived from the workspace-path refs
    rather than from string elements only.  A workspace path is the same
    obligation regardless of which envelope form declared it.
    """
    rec = dict(row)
    rec["evidence"] = json.loads(rec.get("evidence") or "{}")
    raw_deps = rec.get("depends_on_paths") or "[]"
    decoded = json.loads(raw_deps) if isinstance(raw_deps, str) else list(raw_deps)
    typed: list[dict] = []
    paths: list[str] = []
    for item in decoded:
        if isinstance(item, dict):
            typed.append(item)
            if str(item.get("kind") or DependencyKind.WORKSPACE_PATH.value) == (
                DependencyKind.WORKSPACE_PATH.value
            ):
                reference = str(item.get("reference") or "")
                if reference:
                    paths.append(reference)
        else:
            paths.append(str(item))
    rec["depends_on_paths"] = tuple(paths)
    rec["depends_on"] = tuple(typed)
    rec["invalidated_by"] = list(invalidations)
    return rec


async def save_claim_row(db, record: dict) -> str:
    """Persist one claim record as an authoritative upsert."""
    claim_id = str(record["id"])
    depends_on = record.get("depends_on") or ()
    if depends_on:
        encoded_refs = json.dumps(
            [ref if isinstance(ref, dict) else ref.to_record() for ref in depends_on]
        )
    else:
        encoded_refs = json.dumps(
            [str(p) for p in (record.get("depends_on_paths") or ())]
        )  # legacy path strings
    values = (
        claim_id,
        record.get("task_id"),
        record.get("text"),
        record.get("status", "VERIFIED"),
        json.dumps(dict(record.get("evidence") or {})),
        encoded_refs,
        _now(),
    )
    await db.execute(_SAVE_CLAIM_SQL, values)
    return claim_id


def _decode_invariant(row: dict) -> dict:
    row["required"] = bool(row.get("required", 0))
    try:
        row["definition"] = json.loads(row.get("definition") or "{}")
    except (TypeError, ValueError):
        row["definition"] = {}
    return row


def _decode_invariant_result(row: dict) -> dict:
    row["passed"] = bool(row.get("passed", 0))
    try:
        row["details"] = json.loads(row.get("details") or "{}")
    except (TypeError, ValueError):
        row["details"] = {}
    return row


def _now() -> str:
    return datetime.now(UTC).isoformat()
