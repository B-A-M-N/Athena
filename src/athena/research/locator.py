"""Best-effort locator validation for extraction-proposal evidence."""

from __future__ import annotations

from collections.abc import Mapping

__all__ = ["validate_locator"]


def validate_locator(locator: Mapping, content: bytes, excerpt: str) -> bool:
    """Check that a supplied locator points at the excerpt's actual position.

    Only page/offset/line keys are validated. Absent or unknown keys pass:
    the excerpt byte-match already proves the content, and a locator is
    provenance enrichment, not the primary boundary.
    """
    try:
        content_text = content.decode("utf-8")
    except UnicodeDecodeError:
        return True
    if "offset" in locator:
        try:
            offset = int(locator["offset"])
        except (TypeError, ValueError):
            return False
        if offset < 0 or offset > len(content_text):
            return False
        if not content_text[offset : offset + len(excerpt)] == excerpt:
            return False
    if "line" in locator:
        try:
            line = int(locator["line"])
        except (TypeError, ValueError):
            return False
        if line < 1:
            return False
        lines = content_text.splitlines()
        if line > len(lines):
            return False
        if excerpt not in lines[line - 1]:
            return False
    if "page" in locator:
        # Page boundaries require a renderer; without one, accept the byte
        # match as sufficient and do not pretend page validation happened.
        pass
    return True
