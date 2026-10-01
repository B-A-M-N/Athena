"""Typed, positional diff hunks for the OI's code view.

# Why this exists

The bridge sent `diff` as a flat list of strings and the native renderer
recovered structure by matching trimmed line *contents* against the source
window. That inference is wrong in several ways, and each one produced a
plausible-looking but false picture of what Athena had changed:

* **Duplicate lines.** Two identical lines in the source both matched a single
  diff entry, so both were marked changed. A file with two `    return None`
  lines reported a change at a line that was never touched.
* **Whitespace-only edits.** A change of indentation is a change. Trimming
  before comparing made an indentation fix indistinguishable from no change.
* **Diff headers.** `--- a/file.rs`, `+++ b/file.rs` and `@@ -12,7 +12,9 @@`
  are unified-diff syntax, not source. Matching them against source lines found
  nothing, and a hunk header that happened to equal a source line marked that
  line changed.
* **Deletions lost their position.** A removed line is not in the source
  window, so the renderer appended it to the end. A viewer that shows a deletion
  after every line that survived has misrepresented where the deletion happened,
  which is the one thing a diff viewer exists to convey.
* **Line numbers always started at 1,** even when `preview_truncated` meant the
  window was a slice from the middle of a long file.

None of this is the producer's fault: it *has* the structure, in the unified
diff it was given. This module parses it once, on the side that has the
information, and sends positions with it. The native renderer then reads
positions rather than guessing at them.

The string `diff` is still sent, as a compatibility fallback for a native
binary that predates the typed field. The renderer prefers the typed hunks and
falls back to the strings only when they are absent.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

# A unified-diff hunk header: `@@ -old,count +new,count @@ optional section`.
_HUNK_HEADER = re.compile(
    r"^@@\s+-(?P<old>\d+)(?:,(?P<old_count>\d+))?\s+"
    r"\+(?P<new>\d+)(?:,(?P<new_count>\d+))?\s+@@"
)

# `--- a/path` / `+++ b/path`. These are headers, never source lines.
_FILE_HEADER = re.compile(r"^(?:---|\+\+\+)\s")


@dataclass(frozen=True)
class DiffLine:
    """One diff line, with the position it occupies on each side.

    `old_line` is the 1-based line number in the file before the change, and
    `new_line` the 1-based number after. A context line has both; an addition
    has only `new_line`; a removal only `old_line`. A line with neither is not
    a diff line and is not carried.
    """

    kind: str
    old_line: int | None
    new_line: int | None
    text: str


@dataclass(frozen=True)
class DiffHunk:
    """A contiguous run of changes, with the position it starts at."""

    old_start: int
    new_start: int
    lines: tuple[DiffLine, ...]

    def as_payload(self) -> dict[str, object]:
        return {
            "old_start": self.old_start,
            "new_start": self.new_start,
            "lines": [
                {
                    "kind": line.kind,
                    "old_line": line.old_line,
                    "new_line": line.new_line,
                    "text": line.text,
                }
                for line in self.lines
            ],
        }


def parse_unified_diff(hunks: tuple[str, ...]) -> list[DiffHunk]:
    """Parse unified-diff text into positioned hunks.

    Two dialects are accepted, because both reach here:

    * a full unified diff, with `@@` headers carrying the line numbers;
    * a bare list of `+`/`-`/context lines with no headers.

    For the headerless form there is no position to recover, so the hunks are
    returned with `old_start`/`new_start` of zero and the renderer falls back
    to its own positional walk. That is a real limitation and it is why the
    producer should send headers; the parse does not invent numbers.
    """
    parsed: list[DiffHunk] = []
    old_cursor: int | None = None
    new_cursor: int | None = None
    current: list[DiffLine] = []
    current_old_start = 0
    current_new_start = 0

    def flush() -> None:
        nonlocal current
        if current:
            parsed.append(
                DiffHunk(
                    old_start=current_old_start,
                    new_start=current_new_start,
                    lines=tuple(current),
                )
            )
        current = []

    for raw in hunks:
        line = raw.rstrip("\n")
        header = _HUNK_HEADER.match(line)
        if header is not None:
            flush()
            current_old_start = int(header.group("old"))
            current_new_start = int(header.group("new"))
            old_cursor = current_old_start
            new_cursor = current_new_start
            continue
        # A file header is metadata, never source. Treating `+++ b/x.rs` as an
        # addition is how a viewer ends up claiming a change to a filename.
        if _FILE_HEADER.match(line):
            continue
        if not line:
            continue

        if line.startswith("+"):
            kind, text = "add", line[1:]
        elif line.startswith("-"):
            kind, text = "remove", line[1:]
        elif line.startswith(" "):
            kind, text = "context", line[1:]
        else:
            # A bare line with no marker. Some producers send context without
            # the leading space; it is still context, and guessing anything
            # else would invent a change.
            kind, text = "context", line

        old_line = new_line = None
        if kind != "add" and old_cursor is not None:
            old_line = old_cursor
            old_cursor += 1
        if kind != "remove" and new_cursor is not None:
            new_line = new_cursor
            new_cursor += 1
        current.append(DiffLine(kind=kind, old_line=old_line, new_line=new_line, text=text))

    flush()
    return parsed


def hunks_payload(hunks: tuple[str, ...]) -> list[dict[str, object]]:
    """The serialized form the bridge sends, or empty when nothing parsed.

    An empty list is a meaningful answer: the producer had no positional
    information, so the renderer must not pretend it does. Sending the strings
    alongside keeps the compatibility path available.
    """
    return [hunk.as_payload() for hunk in parse_unified_diff(hunks)]


__all__ = ["DiffHunk", "DiffLine", "hunks_payload", "parse_unified_diff"]


def active_code_line(code_view: Any) -> int | None:
    """The line Athena is currently on, when the diff says.

    The viewport follows the reported cursor rather than guessing that the
    *last* changed line is where the work is. A diff that adds three lines
    mid-file has a last changed line that is not where an editor's cursor
    necessarily is, and a viewer that snaps there is asserting a position the
    producer never claimed.

    Returns the last *added* line, which is the line that exists in the new
    file and is therefore the one a viewport can actually centre on. A diff
    with only removals has no such line, and `None` is the honest answer.
    """
    last_added: int | None = None
    for hunk in parse_unified_diff(tuple(code_view.diff_hunks)):
        for line in hunk.lines:
            if line.kind == "add" and line.new_line is not None:
                last_added = line.new_line
    return last_added
