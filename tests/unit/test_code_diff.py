"""Typed diff parsing: positions, not inference.

The OI used to recover diff structure on the native side by matching trimmed
line text. These tests pin the producer-side parse that replaced it, because
every failure it was meant to prevent is a failure of *position*, and a test
that only checks the text was carried through would not notice.
"""

from __future__ import annotations

import pytest

from athena.presentation.code_diff import (
    DiffLine,
    DiffHunk,
    hunks_payload,
    parse_unified_diff,
)


def test_a_full_unified_diff_yields_positions_on_both_sides() -> None:
    diff = (
        "--- a/src/main.rs",
        "+++ b/src/main.rs",
        "@@ -12,4 +12,4 @@ fn main() {",
        "     let x = 1;",
        "-    let y = 2;",
        "+    let y = 3;",
        "     println!(\"{x} {y}\");",
    )
    (hunk,) = parse_unified_diff(diff)
    assert hunk.old_start == 12
    assert hunk.new_start == 12
    assert hunk.lines == (
        DiffLine("context", 12, 12, "    let x = 1;"),
        DiffLine("remove", 13, None, "    let y = 2;"),
        DiffLine("add", None, 13, "    let y = 3;"),
        DiffLine("context", 14, 14, '    println!("{x} {y}");'),
    )


def test_a_removal_keeps_the_line_it_occupied() -> None:
    """The one thing a diff viewer exists to convey.

    A removal is not in the new file, so a renderer that matches source text
    cannot find it and appends it to the end. The position is the difference
    between a diff and a list of changes.
    """
    (hunk,) = parse_unified_diff(("@@ -40,2 +40,1 @@", "-    removed();", "     kept();"))
    removed = [line for line in hunk.lines if line.kind == "remove"]
    assert len(removed) == 1
    assert removed[0].old_line == 40
    assert removed[0].new_line is None


def test_file_headers_are_not_source_lines() -> None:
    """`--- a/x.rs` is diff syntax, not a deletion of a line reading `- a/x.rs`.

    Treating a header as a change is how a viewer claims an edit to a filename.
    """
    parsed = parse_unified_diff(("--- a/src/lib.rs", "+++ b/src/lib.rs"))
    assert parsed == []


def test_hunk_headers_are_not_source_lines() -> None:
    parsed = parse_unified_diff(("@@ -12,7 +12,9 @@ fn main() {", "+    work();"))
    (hunk,) = parsed
    # The header is consumed, not carried as a context line.
    assert all(line.text != "@@ -12,7 +12,9 @@ fn main() {" for line in hunk.lines)
    assert [line.kind for line in hunk.lines] == ["add"]


def test_positions_advance_across_the_hunk() -> None:
    """Both cursors move, and only the side that has a line moves.

    A hunk's numbering is the whole reason it carries `@@` at all; a parser
    that emitted the same number for every line would be worse than none,
    because it would look authoritative.
    """
    (hunk,) = parse_unified_diff(
        (
            "@@ -5,4 +5,5 @@",
            " context one",
            "-removed",
            "+added one",
            "+added two",
            " context two",
        )
    )
    kinds = [(line.kind, line.old_line, line.new_line) for line in hunk.lines]
    assert kinds == [
        ("context", 5, 5),
        ("remove", 6, None),
        ("add", None, 6),
        ("add", None, 7),
        ("context", 7, 8),
    ]


def test_multiple_hunks_are_kept_separate() -> None:
    parsed = parse_unified_diff(
        (
            "@@ -10,1 +10,1 @@",
            "-first",
            "+first changed",
            "@@ -90,1 +90,1 @@",
            "-second",
            "+second changed",
        )
    )
    assert [hunk.old_start for hunk in parsed] == [10, 90]
    assert [hunk.new_start for hunk in parsed] == [10, 90]


def test_a_headerless_diff_yields_no_positions() -> None:
    """No headers means no positions, and the parse says so.

    Inventing numbers would be worse than reporting none: a line number the
    renderer draws is a claim about the file, and an invented one is a false
    claim. Zero is the documented "unknown" marker.
    """
    (hunk,) = parse_unified_diff(("+added", " context"))
    assert hunk.old_start == 0
    assert hunk.new_start == 0


def test_an_empty_diff_yields_no_hunks() -> None:
    assert parse_unified_diff(()) == []
    assert hunks_payload(()) == []


def test_the_payload_is_serialisable_and_keeps_the_shape() -> None:
    (hunk,) = parse_unified_diff(("@@ -1,1 +1,1 @@", "-old", "+new"))
    payload = hunks_payload(("-old",))
    assert payload == [
        {
            "old_start": 0,
            "new_start": 0,
            "lines": [
                {"kind": "remove", "old_line": None, "new_line": None, "text": "old"}
            ],
        }
    ]


def test_a_line_with_no_marker_is_context_not_a_change() -> None:
    """Some producers omit the leading space on context lines.

    Guessing that such a line is an addition would invent a change the
    producer never reported.
    """
    (hunk,) = parse_unified_diff(("     indented context", "bare context"))
    assert [line.kind for line in hunk.lines] == ["context", "context"]
    assert [line.text for line in hunk.lines] == ["    indented context", "bare context"]


def test_a_hunk_is_immutable() -> None:
    """The parsed result is a value, not a builder the caller can mutate.

    A renderer that adjusted the hunks in place would be editing the truth it
    was given, and the value would no longer be what the producer reported.
    """
    hunk = DiffHunk(old_start=1, new_start=1, lines=(DiffLine("add", None, 1, "x"),))
    with pytest.raises(AttributeError):
        hunk.old_start = 2  # type: ignore[misc]
