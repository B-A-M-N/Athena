"""Bounded transcript windows around an owned anchor message.

Split out of :class:`~athena.state.messages.MessageStore` at a real ownership
boundary: the store owns rows and queries; this module owns the *windowing
rule* -- how many messages before and after an anchor to return, and how to
order them.

Two behaviours here exist because ``rowid`` is the only reliable ordering:

* messages are positioned by ``rowid``, not by timestamp or id. Two messages
  can share a timestamp, and an id is not monotonic, so any other ordering can
  return a window that is not actually contiguous.
* the "before" rows are fetched descending and then **reversed**, so the caller
  receives transcript order. Reading them straight out would hand back a
  reversed transcript that looks plausible and is not.

When the hit has no ``rowid`` -- an FTS result, for instance -- the window
falls back to the most recent messages for the session rather than guessing a
position. That is a weaker window, and it is preferable to returning messages
from the wrong part of the transcript.
"""

from __future__ import annotations

from typing import Any

__all__ = ["context_around_anchor"]


async def context_around_anchor(
    db: Any,
    *,
    hit: dict,
    before: int,
    after: int,
    list_recent_session_messages: Any,
    row_to_message: Any,
    context_record: Any,
) -> list[dict]:
    """Return bounded messages around one owned transcript anchor."""
    session_id = hit["session_id"]
    hit_rowid = hit.get("_rowid") or hit.get("rowid")
    if hit_rowid is None:
        return [
            context_record(message)
            for message in await list_recent_session_messages(
                session_id, limit=before + after + 1
            )
        ]
    before_rows = (
        await db.fetch_all(
            "SELECT * FROM messages "
            "WHERE session_id = ? AND rowid <= ? "
            "ORDER BY rowid DESC LIMIT ?",
            (session_id, hit_rowid, before + 1),
        )
        if before >= 0
        else []
    )
    if before == 0:
        before_rows = before_rows[:1]
    after_rows = await db.fetch_all(
        "SELECT * FROM messages WHERE session_id = ? AND rowid > ? ORDER BY rowid ASC LIMIT ?",
        (session_id, hit_rowid, after),
    )
    before_messages = [row_to_message(r) for r in reversed(before_rows)]
    after_messages = [row_to_message(r) for r in after_rows]
    all_messages = before_messages + after_messages
    return [context_record(m) for m in all_messages]
