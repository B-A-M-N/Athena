"""Predecessor/successor held-out evaluation for generated revisions."""

from __future__ import annotations

import time
from dataclasses import replace
from typing import Any

__all__ = ["compare_revision_against_predecessor"]


def _eligible_inputs(cap: Any) -> list[dict[str, Any]]:
    by_digest: dict[str, dict[str, Any]] = {}
    for arguments in cap.representative_inputs or []:
        if not isinstance(arguments, dict):
            continue
        try:
            from athena.synthesis.helpers import _admit_generated_input

            if not _admit_generated_input(cap, arguments):
                by_digest[repr(sorted(arguments.items()))] = dict(arguments)
        except (TypeError, ValueError):
            continue
    return list(by_digest.values())[:16]


async def compare_revision_against_predecessor(
    engine: Any,
    cap: Any,
    *,
    workspace: Any = None,
    task_id: str | None = None,
) -> dict[str, Any]:
    """Run predecessor and successor over the same bounded accepted corpus."""
    snapshot = cap.predecessor_snapshot
    if not snapshot:
        return {"status": "not_applicable", "successor_not_worse": True}
    predecessor = engine.synthesize(
        name=snapshot.get("name") or cap.name,
        description=snapshot.get("description") or cap.description,
        code=snapshot["code"],
        runtime=snapshot.get("runtime") or "python",
        input_schema=dict(snapshot["input_schema"]),
        output_schema=dict(snapshot["output_schema"] or {}) or None,
        effects=cap.effects,
        task_id=task_id,
        family_id=snapshot["family_id"],
        revision=int(snapshot["revision"]),
        representative_inputs=list(cap.representative_inputs),
    )
    cases = [dict(case) for case in snapshot.get("validation_cases") or []]
    representative = _eligible_inputs(predecessor)
    cases.extend(
        {"args": arguments, "expect_valid": True, "holdout_source": "historical_input"}
        for arguments in representative
    )
    started = time.perf_counter()
    before = await engine.validate(
        replace(predecessor, lifecycle_state="VALIDATED"),
        cases,
        tier="task",
        workspace_root=getattr(workspace, "root", None),
        workspace=workspace,
        task_id=task_id,
    )
    before_ms = (time.perf_counter() - started) * 1000
    started = time.perf_counter()
    successor_probe = replace(
        cap,
        validation_cases=[],
        oracle_receipts=(),
        validation={},
    )
    after = await engine.validate(
        successor_probe,
        cases,
        tier="task",
        workspace_root=getattr(workspace, "root", None),
        workspace=workspace,
        task_id=task_id,
    )
    after_ms = (time.perf_counter() - started) * 1000
    before_details = before.validation.get("details") or []
    after_details = after.validation.get("details") or []
    regressions = [
        {
            "case": index,
            "predecessor_passed": before_item.get("passed") is True,
            "successor_passed": after_item.get("passed") is True,
        }
        for index, (before_item, after_item) in enumerate(
            zip(before_details, after_details, strict=False), 1
        )
        if before_item.get("passed") is True and after_item.get("passed") is not True
    ]
    result = {
        "status": "compared",
        "predecessor_revision": int(snapshot["revision"]),
        "successor_revision": int(cap.revision),
        "corpus_size": len(cases),
        "representative_inputs": len(representative),
        "predecessor_passed": int(before.validation.get("cases_passed") or 0),
        "successor_passed": int(after.validation.get("cases_passed") or 0),
        "predecessor_ms": round(before_ms, 3),
        "successor_ms": round(after_ms, 3),
        "regressions": regressions,
        "successor_not_worse": int(after.validation.get("cases_passed") or 0)
        >= int(before.validation.get("cases_passed") or 0),
    }
    cap.validation["holdout_comparison"] = result
    if result["regressions"]:
        cap.validation["all_passed"] = False
        cap.lifecycle_state = "REJECTED"
    return result
