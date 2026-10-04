"""Operator-attached context blocks projected into compiled context.

Split out of :mod:`athena.context.retrieval` at a real ownership boundary:
retrieval assembles context; this module projects attached blocks.

Attached blocks are **mandatory** and operator-authored, unlike research
snippets or memory.  They are therefore rendered as instructions with the
block's own trust class, and their cache zone follows the block's scope:
project/user/global blocks are stable across a session, while task and
session blocks are dynamic.
"""

from __future__ import annotations

import logging
from typing import Any

from athena.context.instructions import (
    provider_role_for_source,
    render_instruction,
    source_for_context,
)
from athena.context.contracts import ContextEntry
from athena.context.selection import estimate_tokens
from athena.protocol.tasks import TaskSpec

__all__ = ["block_scopes", "context_block_entries"]

_logger = logging.getLogger("athena.context")

#: Scopes are searched widest-last; attached-only blocks are bounded.
_STABLE_SCOPES = {"project", "user", "global"}

#: Bound on attached blocks read for one turn.
BLOCK_LIMIT = 64


def block_scopes(task: TaskSpec, *, principal_id: str) -> list[tuple[str, str]]:
    """Scopes searched for attached blocks, most specific first."""
    scopes: list[tuple[str, str]] = [("task", task.id)]
    if task.session_id:
        scopes.append(("session", task.session_id))
    if task.workspace is not None:
        scopes.append(("project", task.workspace.id))
    scopes.extend([("user", principal_id), ("global", "global")])
    return scopes


async def context_block_entries(
    store: Any,
    task: TaskSpec,
    *,
    principal_id: str,
    on_degradation,
) -> list[ContextEntry]:
    """Project attached context blocks for this turn.

    A lookup failure degrades to no blocks rather than failing the turn.
    """
    if store is None:
        return []
    try:
        blocks = await store.list(
            scopes=block_scopes(task, principal_id=principal_id),
            attached_only=True,
            limit=BLOCK_LIMIT,
        )
    except (OSError, RuntimeError, TypeError, ValueError) as exc:
        _logger.warning("attached context lookup failed: %s", exc)
        on_degradation("context_blocks", exc)
        return []
    entries: list[ContextEntry] = []
    for block in blocks or ():
        content = block.bounded_content()
        text = (
            f"[attached context: {block.label}; version {block.version}; "
            f"scope={block.scope}]\n{content}"
        )
        trust = block.trust
        source = source_for_context(block.scope, trust)
        rendered_text = render_instruction(text, source)
        entries.append(
            ContextEntry(
                name=f"context_block:{block.id}:v{block.version}",
                text=rendered_text,
                tokens=estimate_tokens(rendered_text),
                role=provider_role_for_source(source, scope=block.scope, trust=trust),
                category="task_state",
                trust=trust,
                mandatory=True,
                provenance=block.effective_provenance,
                created_at=block.updated_at or block.created_at,
                cache_zone="stable" if block.scope in _STABLE_SCOPES else "dynamic",
            )
        )
    return entries
