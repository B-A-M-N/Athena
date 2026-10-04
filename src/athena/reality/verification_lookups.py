"""Telemetry and project-index lookups for candidate verification.

Split out of :class:`~athena.reality.candidate_verification.CandidateVerificationService`
at a real ownership boundary: the service owns *what must be proven* and
whether a candidate cleared the bar; this module owns the two read-only
lookups that feed it -- reliability telemetry emission and project-index
impact.

Both fail soft, and both for a reason that matters:

* telemetry emission is awaited but never allowed to crash the caller. A
  task that proved itself correctly must not fail because an observability
  sink misbehaved.
* an impact lookup that raises returns ``{}`` rather than propagating. An
  unavailable project index means the plan has no impact evidence, which is
  a weaker plan -- not a verification failure, and certainly not an error the
  candidate should be blamed for.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

__all__ = ["project_index_impact", "record_reliability"]

_logger = logging.getLogger("athena.reality.candidate_verification")


async def record_reliability(task_id: str, *, event_sink: Any = None, **facts: Any) -> dict[str, Any]:
    """Record task-level reliability telemetry.

    The sink is awaited so certification telemetry is durable-observable, not
    a naked fire-and-forget future, but an emission failure is swallowed:
    telemetry must never fail the caller it is describing.
    """
    record = {"task_id": task_id, **facts}
    if event_sink is not None:
        try:
            from athena.protocol.events import make_event

            event = make_event(
                "ReliabilityTelemetry",
                record,
                task_id=task_id,
            )
            await event_sink(event)
        except Exception:  # rationale: telemetry must never crash callers
            _logger.debug("reliability telemetry emission failed for %s", task_id)
    return record


async def project_index_impact(
    provider: Any,
    root: str,
    changed_resources: tuple[str, ...],
) -> dict[str, Any]:
    """Return the project-index impact for changed resources, or ``{}``."""
    if not root or not changed_resources or provider is None:
        return {}
    try:
        index = provider(root)
        if hasattr(index, "__await__"):
            index = await index
        impact = index.impact(list(changed_resources))
        return dict(impact) if isinstance(impact, Mapping) else {}
    except (OSError, RuntimeError, TypeError, ValueError, AttributeError) as exc:
        _logger.warning("project index impact lookup failed: %s", exc)
        return {}


