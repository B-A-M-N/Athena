"""Semantic paraphrase survives strong_matches (item 10 regression)."""

from __future__ import annotations

from athena.context.scoring import strong_matches


class _Rec:
    def __init__(self, content: str, metadata: dict | None = None):
        self.content = content
        self.summary = None
        self.metadata = metadata or {}


def test_zero_lexical_overlap_semantic_hit_survives():
    """A semantic hit with no lexical overlap is not vetoed."""
    objective = "how do I configure the database connection pool"
    rec = _Rec(
        "pgbouncer tuning guide for Postgres",
        metadata={"_athena:scoring_mode": "semantic", "_athena:retrieval_score": 0.9},
    )
    result = strong_matches(objective, [rec])
    assert result == [rec]


def test_zero_lexical_overlap_lexical_hit_is_discarded():
    """A lexical hit with no overlap is still discarded."""
    objective = "how do I configure the database connection pool"
    rec = _Rec("pgbouncer tuning guide for Postgres")
    result = strong_matches(objective, [rec])
    assert result == []


def test_hybrid_mode_survives():
    objective = "fix the login button styling"
    rec = _Rec(
        "CSS button appearance",
        metadata={"_athena:scoring_mode": "hybrid"},
    )
    assert strong_matches(objective, [rec]) == [rec]


def test_explicit_scoring_mode_attribute_still_works():
    objective = "test"
    rec = _Rec("unrelated content")
    rec.scoring_mode = "semantic"
    assert strong_matches(objective, [rec]) == [rec]
