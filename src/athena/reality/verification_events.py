"""Verification progress events for speculative completion.

Split out of :func:`~athena.reality.speculative_completion.prepare_speculative_completion`
at a real ownership boundary: the completion path owns *deciding* whether a
candidate is proven; this module owns telling the world what happened while
the checks ran.

Emission is deliberately separated from the verification call so the checks
themselves stay a single awaited operation. That matters because these events
are observable progress, not evidence: the ``VERIFICATION_COMPLETED`` payload
is a projection of the results that were returned, and the durable record of
what was actually proven is
:meth:`~athena.reality.speculative_completion.record_verification`.

``CAPABILITY_PROGRESS`` is marked ``determinate: True`` here because the total
is known -- unlike streamed output during a capability run, a fixed criterion
set has a real end.
"""

from __future__ import annotations

from typing import Any

from athena.protocol.events import EV

__all__ = ["emit_verification_started", "emit_verification_results"]


async def emit_verification_started(
    coordinator: Any,
    task: Any,
    branch: Any,
    criteria: Any,
) -> None:
    """Announce that verification of one candidate branch has begun."""
    await coordinator._emit(
        EV["VERIFICATION_STARTED"],
        {
            "branch_id": branch.id,
            "criteria": [criterion.id for criterion in criteria],
            "workspace": branch.shadow_workspace.root,
        },
        task,
    )


async def emit_verification_results(
    coordinator: Any,
    task: Any,
    branch: Any,
    results: Any,
) -> None:
    """Emit per-criterion progress and the overall verification outcome."""
    passed = all(item.get("passed") for item in results)
    for index, result in enumerate(results, start=1):
        await coordinator._emit(
            EV["VERIFICATION_CHECK_COMPLETED"],
            {
                "branch_id": branch.id,
                "criterion": result.get("id"),
                "status": "passed" if result.get("passed") else "failed",
                "passed": bool(result.get("passed")),
            },
            task,
        )
        await coordinator._emit(
            EV["CAPABILITY_PROGRESS"],
            {
                "capability_id": "verification",
                "value": index,
                "total": len(results),
                "unit": "checks",
                "determinate": True,
                "message": f"verification checks {index}/{len(results)}",
            },
            task,
        )
    await coordinator._emit(
        EV["VERIFICATION_COMPLETED"],
        {
            "branch_id": branch.id,
            "status": "passed" if passed else "failed",
            "passed": passed,
        },
        task,
    )
