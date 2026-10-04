"""The normalized relation predicate must agree with the pure matcher."""

from __future__ import annotations

import sqlite3

import pytest

from athena.worldstate.dependencies import (
    DependencyChange,
    DependencyKind,
    DependencyRef,
    dependency_matches,
)
from athena.worldstate.dependency_relation import (
    build_relation_match,
    decode_claim_dependencies,
    select_matching_claim_ids,
)


@pytest.fixture()
def db():
    con = sqlite3.connect(":memory:")
    con.row_factory = sqlite3.Row
    con.execute("CREATE TABLE claims(id TEXT, task_id TEXT, status TEXT)")
    con.execute(
        "CREATE TABLE claim_dependencies("
        "claim_id TEXT, kind TEXT, reference TEXT, revision TEXT, digest TEXT)"
    )
    yield con
    con.close()


class _SyncDb:
    """Minimal awaitable adapter over a sqlite3 connection."""

    def __init__(self, con):
        self._con = con

    async def fetch_all_raw(self, sql, params=()):
        return self._con.execute(sql, params).fetchall()


async def _seed(db, rows):
    db.execute("DELETE FROM claims")
    db.execute("DELETE FROM claim_dependencies")
    for claim_id, kind, reference, revision, digest in rows:
        db.execute("INSERT INTO claims VALUES(?, 't1', 'VERIFIED')", (claim_id,))
        db.execute(
            "INSERT INTO claim_dependencies VALUES(?, ?, ?, ?, ?)",
            (claim_id, kind, reference, revision, digest),
        )


def _expected(rows, changes):
    return sorted(
        {
            claim_id
            for claim_id, kind, reference, revision, digest in rows
            for change in changes
            if dependency_matches(
                DependencyRef(
                    kind=DependencyKind(kind),
                    reference=reference,
                    revision=revision,
                    digest=digest,
                ),
                change,
            )
        }
    )


PARITY_CASES = [
    # (stored relation rows, observed changes)
    (
        [("c1", "workspace_path", "src/athena/store.py", None, None)],
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "src/athena/store.py")],
    ),
    (
        [
            ("c1", "workspace_path", "src/", None, None),
            ("c2", "workspace_path", "docs/", None, None),
        ],
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "src/athena/store.py")],
    ),
    # A stored file path is not an ancestor of the directory that contains it.
    (
        [("c1", "workspace_path", "src/athena/a.py", None, None)],
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "src/")],
    ),
    (
        [("c1", "workspace_path", "src", None, None)],
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "src/")],
    ),
    (
        [("c1", "workspace_path", "*", None, None)],
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "anything/at/all")],
    ),
    # LIKE wildcards inside a path are literal.
    (
        [
            ("c1", "workspace_path", "src/100%", None, None),
            ("c2", "workspace_path", "src/1000", None, None),
        ],
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "src/100%")],
    ),
    (
        [
            ("c1", "workspace_path", "src/a_b.py", None, None),
            ("c2", "workspace_path", "src/axxb.py", None, None),
        ],
        [DependencyChange(DependencyKind.WORKSPACE_PATH, "src/a_b.py")],
    ),
    # Version supersession.
    (
        [("c1", "artifact", "a1", "r1", None)],
        [DependencyChange(DependencyKind.ARTIFACT, "a1", revision="r1")],
    ),
    (
        [
            ("c1", "artifact", "a1", "r1", None),
            ("c2", "artifact", "a1", None, None),
        ],
        [DependencyChange(DependencyKind.ARTIFACT, "a1", revision="r1")],
    ),
    (
        [("c1", "artifact", "a1", "r1", "d1")],
        [DependencyChange(DependencyKind.ARTIFACT, "a1", revision="r1", digest="d1")],
    ),
    (
        [("c1", "artifact", "a1", "r1", "d1")],
        [DependencyChange(DependencyKind.ARTIFACT, "a1", revision="r1", digest="d2")],
    ),
    (
        [("c1", "artifact", "a1", None, "d1")],
        [DependencyChange(DependencyKind.ARTIFACT, "a1", digest="d1")],
    ),
    (
        [("c1", "environment", "env_abc", None, None)],
        [DependencyChange(DependencyKind.ENVIRONMENT, "env_abc")],
    ),
    # Mixed batches.
    (
        [
            ("c1", "workspace_path", "a", None, None),
            ("c2", "workspace_path", "b", None, None),
            ("c3", "workspace_path", "c", None, None),
        ],
        [
            DependencyChange(DependencyKind.WORKSPACE_PATH, "a"),
            DependencyChange(DependencyKind.WORKSPACE_PATH, "c"),
        ],
    ),
    (
        [
            ("c1", "workspace_path", "a", None, None),
            ("c2", "artifact", "z", None, None),
        ],
        [
            DependencyChange(DependencyKind.WORKSPACE_PATH, "a"),
            DependencyChange(DependencyKind.ARTIFACT, "z"),
        ],
    ),
]


@pytest.mark.parametrize(("rows", "changes"), PARITY_CASES)
async def test_relation_predicate_matches_pure_matcher(db, rows, changes):
    await _seed(db, rows)
    match = build_relation_match(changes)
    got = await select_matching_claim_ids(_SyncDb(db), match, task_id="t1")
    assert sorted(got) == _expected(rows, changes)


async def test_empty_change_batch_matches_nothing(db):
    await _seed(db, [("c1", "workspace_path", "src/", None, None)])
    match = build_relation_match([])
    assert await select_matching_claim_ids(_SyncDb(db), match, task_id="t1") == set()


async def test_task_scope_is_respected(db):
    db.execute("INSERT INTO claims VALUES('c1', 't2', 'VERIFIED')")
    db.execute("INSERT INTO claim_dependencies VALUES('c1', 'workspace_path', 'src/', NULL, NULL)")
    match = build_relation_match([DependencyChange(DependencyKind.WORKSPACE_PATH, "src/x")])
    assert await select_matching_claim_ids(_SyncDb(db), match, task_id="t1") == set()
    assert await select_matching_claim_ids(_SyncDb(db), match, task_id="t2") == {"c1"}


class TestDecodeClaimDependencies:
    def test_legacy_paths_become_typed_workspace_refs(self):
        refs = decode_claim_dependencies({"depends_on_paths": ["src/", "docs/"]})
        assert [(r.kind, r.reference) for r in refs] == [
            (DependencyKind.WORKSPACE_PATH, "src/"),
            (DependencyKind.WORKSPACE_PATH, "docs/"),
        ]

    def test_typed_envelope_preserves_kind_and_versions(self):
        refs = decode_claim_dependencies(
            {
                "depends_on": [
                    {
                        "kind": "artifact",
                        "reference": "art-1",
                        "revision": "r1",
                        "digest": "d1",
                    }
                ]
            }
        )
        assert len(refs) == 1
        assert refs[0].kind is DependencyKind.ARTIFACT
        assert refs[0].reference == "art-1"
        assert refs[0].revision == "r1"
        assert refs[0].digest == "d1"

    def test_duplicate_dependencies_are_written_once(self):
        refs = decode_claim_dependencies(
            {
                "depends_on_paths": ["src/"],
                "depends_on": [{"kind": "workspace_path", "reference": "src/"}],
            }
        )
        assert [r.reference for r in refs] == ["src/"]

    def test_blank_reference_is_dropped(self):
        assert decode_claim_dependencies({"depends_on_paths": ["", None]}) == ()

    def test_record_with_no_dependencies(self):
        assert decode_claim_dependencies({"id": "c1"}) == ()
