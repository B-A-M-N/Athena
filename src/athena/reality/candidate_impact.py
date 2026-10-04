"""Candidate impact analysis for speculative completion.

Split out of :func:`~athena.reality.speculative_completion.prepare_speculative_completion`
at a real ownership boundary: the completion path owns *verifying and
promoting* a candidate; this module owns measuring what the candidate actually
changed.

The measurement is best-effort by design. If the shadow diff or the project
index is unavailable the result is empty, not an error -- an unavailable index
means the completion plan has less evidence to work with, which is a weaker
plan rather than a failed verification. Failing the whole completion because an
index read raised would let an observability dependency block real work.

What is *not* best-effort is the caller's use of the result: a mutation
objective with an empty changed-resource set is refused downstream, because
passing tests against an unchanged clone are not proof that the requested work
was performed.
"""

from __future__ import annotations

import logging
from typing import Any

__all__ = ["candidate_impact"]

_logger = logging.getLogger("athena.reality")


async def candidate_impact(coordinator: Any, branch: Any) -> tuple[tuple[str, ...], dict[str, Any]]:
    """Return ``(changed_resources, project_index_impact)`` for one candidate."""
    changed_resources: tuple[str, ...] = ()
    impact: dict[str, Any] = {}
    try:
        changes = await coordinator._shadow.diff(branch) if coordinator._shadow else {}
        changed_resources = tuple(
            sorted(
                set(changes.get("modified", ()))
                | set(changes.get("added", ()))
                | set(changes.get("deleted", ()))
            )
        )
        impact = await coordinator._candidate_verification.impact_for(
            branch.base_workspace.root, changed_resources
        )
    except (OSError, RuntimeError, TypeError, ValueError, AttributeError) as exc:
        _logger.warning("candidate impact analysis failed: %s", exc)
    return changed_resources, impact
