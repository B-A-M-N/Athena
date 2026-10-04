"""Durable transcript-prefix cloning for causal task forks.

Split out of :mod:`athena.causal.fork` at a real ownership boundary: the
forker owns *where* a fork happens and what causal boundary it uses; this
module owns materializing a session that contains only the messages at or
before that boundary.

Three properties make this more than a copy loop:

* **The join boundary is conservative.** Messages are append-only and carry no
  event sequence, so the durable event *timestamp* is the join key: a message
  created after the chosen event is never copied. Preferring to omit a message
  that may belong to the fork's past is the safe direction; including one that
  does not would silently rewrite history.
* **The write is atomic.** Creation and transcript copy happen in one state
  transaction, so a crash or exception cannot expose a session holding a
  partial prefix. The compatibility path for older embedders, which cannot do
  that, deletes the orphan session on failure instead.
* **Every copy is traceable.** Cloned messages carry
  ``causal_fork_source_message``/``_source_session`` and the new session
  records the boundary watermark, so a reconstruction can be audited back to
  the prefix it came from.
"""

from __future__ import annotations

import logging
from dataclasses import replace
from typing import Any

from athena.protocol.ids import new_id

__all__ = ["clone_session_prefix"]

_logger = logging.getLogger("athena.causal.fork")


async def clone_session_prefix(
    *,
    sessions: Any,
    messages: Any,
    session_id: str | None,
    boundary_timestamp: Any,
    message_watermark: int,
    parent_task_id: str,
    after_event_sequence: int,
    principal_id: str | None = None,
    project_id: str | None = None,
) -> str | None:
    """Create a session holding only the messages at the causal boundary."""
    if session_id is None or sessions is None or messages is None:
        return None

    if hasattr(messages, "list_session_messages_through_ordinal"):
        selected = await messages.list_session_messages_through_ordinal(
            session_id, message_watermark
        )
    else:
        count = await messages.count_session_messages(session_id)
        source = await messages.list_session_messages(
            session_id,
            limit=max(count, 1),
            offset=0,
        )
        selected = [
            message
            for message in source
            if boundary_timestamp is None or message.created_at <= boundary_timestamp
        ]
    fork_session_id = new_id("session")
    cloned = [
        replace(
            message,
            id=new_id("msg"),
            metadata={
                **dict(message.metadata or {}),
                "causal_fork_source_message": message.id,
                "causal_fork_source_session": session_id,
            },
        )
        for message in selected
    ]
    metadata = {
        "causal_fork_of_task": parent_task_id,
        "causal_fork_after_event": after_event_sequence,
        "causal_source_session": session_id,
        "causal_message_count": len(cloned),
        "causal_message_watermark": int(message_watermark),
    }
    # State owns this transaction: an exception or process crash cannot
    # expose a session with a partially copied transcript.
    if hasattr(sessions, "create_with_messages"):
        await sessions.create_with_messages(
            fork_session_id,
            cloned,
            parent_id=session_id,
            principal_id=principal_id,
            project_id=project_id,
            metadata=metadata,
        )
        return fork_session_id
    # Compatibility for older embedders: retain the old behavior only
    # when the state port does not yet expose the atomic seam.
    try:
        await sessions.create(
            fork_session_id,
            parent_id=session_id,
            principal_id=principal_id,
            project_id=project_id,
            metadata=metadata,
        )
        for message in cloned:
            await messages.append_to_session(fork_session_id, message)
    except Exception:
        try:
            await sessions.delete_if_orphaned(fork_session_id)
        except Exception:
            _logger.exception("failed to remove partial fork session %s", fork_session_id)
        raise
    return fork_session_id
