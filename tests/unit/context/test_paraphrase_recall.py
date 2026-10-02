"""Paraphrase-recall tests for memory retrieval (audit item 11)."""

from __future__ import annotations

from athena.context.scoring import strong_matches


class _Record:
    def __init__(self, content: str, scoring_mode: str = "lexical") -> None:
        self.content = content
        self.scoring_mode = scoring_mode


def test_paraphrase_with_semantic_score_survives_lexical_veto():
    """A semantic hit whose wording differs survives the WORK-mode filter."""
    records = [
        _Record("we agreed to lock package versions for reproducibility", scoring_mode="semantic")
    ]
    kept = strong_matches("dependency pinning decision", records)
    assert kept, "semantic hit erased by lexical overlap floor"


def test_lexical_hit_without_floor_still_filtered():
    records = [_Record("unrelated conversation about weather patterns")]
    kept = strong_matches("dependency pinning decision", records)
    assert not kept


def test_lexical_hit_above_floor_kept():
    records = [_Record("dependency pinning decision was finalized today")]
    kept = strong_matches("dependency pinning decision", records)
    assert kept
