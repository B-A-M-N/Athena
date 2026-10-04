"""Full-text search over durable conversation history.

Split out of :class:`~athena.state.messages.MessageStore` at a real ownership
boundary: the store owns appending and reading rows; this module owns the
read-only *query* -- what FTS5 is asked for and how ownership is enforced.

Two rules define the query and both are about containment:

* **Scope is explicit and closed.** Either the caller names session ids, or the
  host supplies a principal ownership filter. There is no cross-principal mode
  and no unbounded-global mode; a request with neither returns nothing rather
  than everything.

* **The query text is never parsed as FTS5 syntax.** Free text is reduced to a
  quoted OR-expression of barewords first, so an operator's natural language --
  quotes, ``NEAR``, column filters, asterisks -- cannot reach the parser as
  syntax. Without that, a user searching for ``a NEAR b`` would be running a
  proximity query they never asked for.

Ordering is bm25 relevance first, newest first on ties. The ``_rowid`` a hit
carries internally is used to read its context window from the same session and
is then removed before the result is returned -- it is a query detail, not
something a caller should depend on.
"""

from __future__ import annotations

from typing import Any

__all__ = ["sanitize_fts_query", "search_messages"]


async def search_messages(
    db: Any,
    query: str,
    *,
    principal_id: str | None = None,
    project_id: str | None = None,
    session_ids: tuple[str, ...] | list[str] | None = None,
    limit: int = 20,
    context_window: int = 0,
    hit_to_record: Any,
    context_around_hit: Any,
) -> list[dict]:
    """FTS5 search over historical conversation text.

    Scope is explicit and closed: either the caller names session ids or
    the host supplies a principal ownership filter. There is no
    cross-principal or unbounded-global mode. Each hit
    carries provenance (session, role, timestamp, message id) and, on
    request, a bounded chronological context window read from the same
    session. Matches are ordered by bm25 relevance, newest first on ties.
    """
    match = sanitize_fts_query(query)
    if not match or limit <= 0 or (not session_ids and not principal_id):
        return []
    predicates = ["messages_fts MATCH ?"]
    params: list[Any] = [match]
    if session_ids:
        placeholders = ", ".join("?" for _ in session_ids)
        predicates.append(f"messages.session_id IN ({placeholders})")
        params.extend(session_ids)
    if principal_id:
        predicates.append(
            "COALESCE(sessions.principal_id, json_extract(sessions.metadata, '$.principal_id')) = ?"
        )
        params.append(principal_id)
    if project_id:
        predicates.append(
            "COALESCE(sessions.project_id, json_extract(sessions.metadata, '$.project_id')) = ?"
        )
        params.append(project_id)
    params.append(limit)
    rows = await db.fetch_all(
        "SELECT messages.*, messages.rowid AS _rowid, bm25(messages_fts) AS _rank "
        "FROM messages JOIN messages_fts ON messages_fts.rowid = messages.rowid "
        "JOIN sessions ON sessions.id = messages.session_id "
        "WHERE " + " AND ".join(predicates) + " "
        "ORDER BY _rank ASC, messages.created_at DESC, messages.rowid DESC "
        "LIMIT ?",
        tuple(params),
    )
    results = [hit_to_record(row) for row in rows]
    for result, row in zip(results, rows, strict=True):
        result["_rowid"] = row.get("_rowid")
    if context_window > 0:
        for hit in results:
            hit["context"] = await context_around_hit(hit, context_window)
    for hit in results:
        hit.pop("_rowid", None)
    return results


def sanitize_fts_query(query: str) -> str:
    """Reduce free text to a safe FTS5 OR-expression of quoted barewords.

    Mirrors the memory store's sanitizer: operators' natural language must
    never reach the FTS5 parser as syntax (quotes, NEAR, column filters,
    asterisks).
    """
    import re as _re

    tokens: list[str] = []
    for token in _re.findall(r"[a-z0-9_']+", str(query or "").lower()):
        if token not in tokens:
            tokens.append(token)
    return " OR ".join(f'"{token}"' for token in tokens[:32])
