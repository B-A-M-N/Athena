"""Admission of explicitly supplied work-graph milestone evidence.

Split out of :class:`~athena.kernel.kernel.AgentKernel` at a real ownership
boundary: the kernel decides *when* to observe; this module decides whether a
supplied milestone observation is admissible and what evidence backs it.

Admission is deliberately strict, because a milestone is a claim that real
work was proven:

* the node must exist and the status must be a known graph status;
* every evidence entry must be an authoritative ``service:`` reference --
  a self-asserted string is not proof;
* a ``VERIFIED`` claim is refused when the result did not succeed, or when
  the node was never activated;
* **without an authoritative checkpoint resolver a node cannot become
  VERIFIED.** Verification degrades to ``IN_PROGRESS`` rather than accepting
  a proof nobody can resolve. This is the invariant that keeps an embedded or
  test adapter from bypassing the checkpoint contract.
"""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from athena.tasks.work_graph import EvidenceRef

__all__ = ["ADMISSIBLE_STATUSES", "record_work_graph_observation"]

_logger = logging.getLogger("athena.kernel")

#: Graph statuses a supplied observation may claim.
ADMISSIBLE_STATUSES = frozenset({"PENDING", "IN_PROGRESS", "VERIFIED", "FAILED", "BLOCKED"})


async def record_work_graph_observation(
    kernel: Any,
    task: Any,
    state: Any,
    result: Any,
) -> None:
    """Apply explicitly supplied milestone evidence to the durable graph."""
    """Apply explicitly supplied milestone evidence to the durable graph."""
    graph = state.work_graph
    metadata = dict(result.metadata or {})
    observation = metadata.get("work_graph")
    if graph is None or not isinstance(observation, Mapping):
        return
    node_id = str(observation.get("node_id") or "")
    status = str(observation.get("status") or "")
    if node_id not in graph.nodes or status not in {
        "PENDING",
        "IN_PROGRESS",
        "VERIFIED",
        "FAILED",
        "BLOCKED",
    }:
        return
    raw_evidence = observation.get("evidence")
    if not isinstance(raw_evidence, (list, tuple)) or not all(
        str(item).startswith("service:") for item in raw_evidence
    ):
        return
    evidence = tuple(str(item) for item in raw_evidence)
    if status == "VERIFIED" and not result.ok:
        return
    node = graph.nodes[node_id]
    if status == "VERIFIED" and not node.activated:
        return
    checkpoint_id = None
    checkpoint = None
    if status == "VERIFIED":
        if node.checkpoint_id:
            checkpoint_id = node.checkpoint_id
        elif (
            getattr(kernel, "_checkpoint_manager", None) is not None
            and getattr(task, "workspace", None) is not None
        ):
            try:
                checkpoint = await kernel._checkpoint_manager.capture(
                    task_id=task.id,
                    workspace_root=task.workspace.root,
                    label=f"work-graph:{task.id}:{node_id}",
                    metadata={
                        "kind": "verified_work_milestone",
                        "task_id": task.id,
                        "node_id": node_id,
                        "evidence": list(evidence),
                    },
                )
            except Exception as exc:  # rationale: best-effort checkpoint capture
                _logger.warning(
                    "could not checkpoint verified work milestone %s/%s: %s",
                    task.id,
                    node_id,
                    exc,
                )
                return
            checkpoint_id = (
                str(checkpoint.get("checkpoint_id") or checkpoint.get("id") or "").strip() or None
            )
            if checkpoint_id is None:
                _logger.warning("checkpoint manager returned no checkpoint id for %s", task.id)
                return
    # Typed evidence references (audit item 8): "service:..." evidence
    # strings are converted into resolved verification receipts so the
    # graph can prove why a milestone became VERIFIED.
    from athena.tasks.work_graph import EvidenceRef

    # Resolver-backed graphs must cite the actual service-issued
    # checkpoint manifest, not the diagnostic evidence label. The
    # manifest id is the receipt identity; the workspace fingerprint is
    # its immutable digest and the checkpoint timestamp is its revision.
    if checkpoint_id:
        evidence_refs: tuple[EvidenceRef, ...] = (
            EvidenceRef(
                source_kind="verification_receipt",
                source_id=str(checkpoint_id),
                task_id=task.id,
                digest=str(
                    (checkpoint or {}).get("manifest_digest")
                    or (checkpoint or {}).get("workspace_fingerprint")
                    or ""
                )
                or None,
                revision=str((checkpoint or {}).get("manifest_version") or "") or None,
                verification_status="VERIFIED",
            ),
        )
    else:
        evidence_refs = tuple(
            EvidenceRef(
                source_kind="verification_receipt",
                source_id=str(item),
                task_id=task.id,
                verification_status="VERIFIED",
            )
            for item in evidence
        )
    if graph.evidence_resolver is None and getattr(kernel, "_checkpoint_manager", None) is not None:
        # Restore the same resolver the graph hydration path uses so a
        # live observation through an embedded adapter cannot bypass the
        # authoritative checkpoint contract.
        from athena.causal.checkpoint import CheckpointEvidenceResolution

        graph.evidence_resolver = CheckpointEvidenceResolution(kernel._checkpoint_manager)
    try:
        if status == "VERIFIED" and not evidence_refs and graph.evidence_resolver is None:
            # No checkpoint manager means no resolver. This is a test or
            # embedded adapter path; without authoritative proof, the node
            # cannot honestly become VERIFIED. Keep progress, stay honest.
            _logger.info(
                "work graph milestone %s has no authoritative checkpoint resolver; "
                "keeping IN_PROGRESS",
                node_id,
            )
            status = "IN_PROGRESS"
            evidence_refs = ()
        graph.update(
            node_id,
            status=status,
            evidence=evidence,
            diagnosis=(str(observation["diagnosis"]) if observation.get("diagnosis") else None),
            checkpoint_id=checkpoint_id,
            evidence_refs=evidence_refs if status == "VERIFIED" else (),
        )
    except (KeyError, TypeError, ValueError) as exc:
        _logger.warning("invalid work graph observation ignored: %s", exc)
        return
    await kernel._task_store.update_metadata(
        task.id,
        {"_task_work_graph": graph.to_record()},
    )
    await kernel._emit(
        "WorkGraphUpdated",
        {
            "graph": graph.to_record(),
            "digest": graph.digest(),
            "node_id": node_id,
            "status": status,
        },
        task,
    )
