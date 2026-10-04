"""Normalized claim-dependency relation projection (migrations 060/062).

The normalized ``claim_dependencies`` rows are the authoritative invalidation
index.  This module owns the SQL relation projection: which stored refs a
batch of typed :class:`~athena.worldstate.dependencies.DependencyChange`
observations match, and how a claim record's declared dependencies are written
into that relation.

Both the legacy string-path envelope and the typed ref envelope must produce
identical relation rows, because the relation -- not the JSON column -- is
what invalidation JOINs against.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from typing import Any

from athena.worldstate.dependencies import DependencyChange, DependencyKind, DependencyRef

__all__ = [
    "RelationMatch",
    "build_relation_match",
    "decode_claim_dependencies",
    "encode_depends_on_json",
    "relation_rows_for_record",
    "select_matching_claim_ids",
]


def _change_kind(change: Any) -> str:
    kind = getattr(change, "kind", "")
    return str(getattr(kind, "value", kind))


def _change_reference(change: Any) -> str:
    return str(getattr(change, "reference", "") or "")


def _change_revision(change: Any) -> str | None:
    revision = getattr(change, "revision", None)
    return None if revision is None else str(revision)


def _change_digest(change: Any) -> str | None:
    digest = getattr(change, "digest", None)
    return None if digest is None else str(digest)


class RelationMatch:
    """The SQL predicate and parameters matching one batch of changes.

    ``sql`` is a parenthesized boolean expression over ``claim_dependencies``
    columns ``(kind, reference, revision, digest)``.  Constructing it in one
    place keeps the store from re-deriving (and mistaking) path semantics.
    """

    __slots__ = ("params", "sql")

    def __init__(self, sql: str, params: Sequence[Any]) -> None:
        self.sql = sql
        self.params = tuple(params)

    @property
    def matches_anything(self) -> bool:
        return self.sql != "1=0"

    def filter_sql(self, *, task_id: str | None) -> str:
        """The full relation lookup for this match within one task scope."""
        scope = " AND c.task_id = ?" if task_id is not None else ""
        return (
            "SELECT DISTINCT cd.claim_id"
            " FROM claim_dependencies AS cd"
            " JOIN claims AS c ON c.id = cd.claim_id"
            " WHERE c.status = 'VERIFIED'" + scope + " AND (" + self.sql + ")"
        )

    def filter_params(self, *, task_id: str | None) -> tuple[Any, ...]:
        # The task scope is bound before the predicate because
        # ``filter_sql`` places ``c.task_id = ?`` ahead of the relation
        # predicate.
        if task_id is None:
            return self.params
        return (task_id, *self.params)


#: LIKE escape character used by every generated workspace-path predicate.
_LIKE_ESCAPE = "!"


def _escape_like(value: str) -> str:
    """Escape LIKE wildcards so path matching stays literal.

    The escape character must itself be doubled.  ``!`` is used rather than a
    backslash because a trailing lone backslash is not a valid SQL string
    literal in SQLite.
    """
    return (
        value.replace(_LIKE_ESCAPE, _LIKE_ESCAPE * 2)
        .replace("%", f"{_LIKE_ESCAPE}%")
        .replace("_", f"{_LIKE_ESCAPE}_")
    )


def _version_identity_sql(change: Any) -> tuple[str, list[Any]]:
    """SQL that is true when a stored ref *is* superseded by a change.

    Mirrors the version tail of
    :func:`~athena.worldstate.dependencies.dependency_matches`: a ref survives
    only when every dimension the change reports is stored and equal.  The
    NULL-safe ``IS`` operator makes that test exact in one predicate --
    ``NOT (revision IS ? AND digest IS ?)`` is false only when the ref pins
    exactly the reported values.  A dimension the ref leaves NULL, or pins to
    a different value, invalidates conservatively.
    """
    dims: list[str] = []
    params: list[Any] = []
    revision = _change_revision(change)
    digest = _change_digest(change)
    if revision is not None:
        dims.append("revision IS ?")
        params.append(revision)
    if digest is not None:
        dims.append("digest IS ?")
        params.append(digest)
    if not dims:
        return "1=1", []
    return "NOT (" + " AND ".join(dims) + ")", params


def build_relation_match(changes: Sequence[DependencyChange]) -> RelationMatch:
    """Build the relation predicate for every supplied typed change.

    Every change in the batch contributes its own clause.  An earlier
    revision of this projection kept only the first workspace-path change's
    parameters, silently ignoring sibling paths in the same batch.
    """
    clauses: list[str] = []
    params: list[Any] = []
    for change in changes or ():
        kind = _change_kind(change)
        reference = _change_reference(change)
        if not kind or not reference:
            continue
        clause_params: list[Any] = [kind]
        if kind == DependencyKind.WORKSPACE_PATH.value:
            # Prefix semantics: a stored ref matches when it names the whole
            # workspace, is exactly the changed path, or is an ancestor
            # directory of it.  `rtrim` reproduces the reference.rstrip("/")
            # + "/" form used by the pure matcher.  LIKE wildcards on both
            # sides are escaped so a path containing % or _ stays literal.
            clause = (
                "(kind = ? AND ("
                "reference = '*'"
                " OR reference = ?"
                " OR ? LIKE rtrim(replace(reference, '!', '!!'), '/') || '/%'"
                " ESCAPE '!'"
                ") AND "
            )
            clause_params.append(reference)
            clause_params.append(_escape_like(reference))
        else:
            clause = "(kind = ? AND reference = ? AND "
            clause_params.append(reference)
        version_sql, version_params = _version_identity_sql(change)
        clauses.append(clause + version_sql + ")")
        params.extend(clause_params)
        params.extend(version_params)
    if not clauses:
        return RelationMatch("1=0", ())
    return RelationMatch("(" + " OR ".join(clauses) + ")", params)


async def select_matching_claim_ids(db, match: RelationMatch, *, task_id: str | None) -> set[str]:
    """Return every VERIFIED claim id matched by the relation predicate."""
    if not match.matches_anything:
        return set()
    rows = await db.fetch_all_raw(
        match.filter_sql(task_id=task_id), match.filter_params(task_id=task_id)
    )
    return {str(row["claim_id"]) for row in rows}


def _coerce_ref(raw: Any) -> DependencyRef | None:
    if isinstance(raw, DependencyRef):
        return raw
    if isinstance(raw, Mapping):
        record: Mapping[str, Any] = dict(raw)
    elif isinstance(raw, str):
        record = {"kind": DependencyKind.WORKSPACE_PATH.value, "reference": raw}
    elif isinstance(raw, Sequence):
        parts = list(raw)
        record = {
            "kind": str(parts[0]) if parts else DependencyKind.WORKSPACE_PATH.value,
            "reference": str(parts[1]) if len(parts) > 1 else "",
        }
    else:
        return None
    try:
        kind = DependencyKind(str(record.get("kind") or DependencyKind.WORKSPACE_PATH.value))
    except ValueError:
        # An unknown dependency domain is still a real dependency.  Preserve
        # it as an opaque workspace-independent reference so invalidation
        # cannot silently drop the claim's declared obligation.
        kind = DependencyKind.ENVIRONMENT
    reference = str(record.get("reference") or "")
    if not reference:
        return None
    return DependencyRef(
        kind=kind,
        reference=reference,
        revision=None if record.get("revision") is None else str(record["revision"]),
        digest=None if record.get("digest") is None else str(record["digest"]),
    )


def decode_claim_dependencies(record: Mapping[str, Any]) -> tuple[DependencyRef, ...]:
    """Decode a claim record's declared dependencies in declaration order.

    Both envelopes decode through the same typed path: the legacy
    ``depends_on_paths`` string form yields workspace-path refs, and the typed
    ``depends_on`` envelope yields its declared kind.  The result is the single
    source for the relation rows a claim must own.
    """
    refs: list[DependencyRef] = []
    seen: set[tuple[str, str]] = set()

    def _add(ref: DependencyRef | None) -> None:
        if ref is None:
            return
        key = (ref.kind.value, ref.reference)
        if key in seen:
            return
        seen.add(key)
        refs.append(ref)

    for raw in record.get("depends_on") or ():
        _add(_coerce_ref(raw))
    for raw_path in record.get("depends_on_paths") or ():
        _add(_coerce_ref(raw_path))
    return tuple(refs)


def relation_rows_for_record(claim_id: str, refs: Sequence[DependencyRef]) -> list[tuple]:
    """Build the normalized relation rows for one claim."""
    return [(claim_id, ref.kind.value, ref.reference, ref.revision, ref.digest) for ref in refs]


def encode_depends_on_json(refs: Sequence[DependencyRef]) -> str:
    """Encode typed refs into the durable ``depends_on_paths`` JSON envelope."""
    return json.dumps([ref.to_record() for ref in refs])
