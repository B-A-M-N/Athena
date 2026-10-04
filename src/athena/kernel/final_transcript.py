"""Transcript message construction for task finalization.

Split out of :mod:`athena.kernel.run_finalizer` at a real ownership boundary:
the finalizer owns *when* a run ends; this module owns what the last messages
of the transcript look like.

The interesting part is :func:`results_message`. A visual capability result is
durable as a normal result *plus* a typed artifact reference -- the image is
deliberately kept out of the result text. Putting raw pixels into the
transcript would bloat durable history and make it unreadable, while a typed
``ArtifactRefBlock`` lets a provider adapter hydrate a model-visible image on
the next turn. So the expansion is additive: the original result block stays,
and the reference is appended beside it.

Only image results are expanded, and only when the block actually carries a
usable URI; anything else is passed through untouched, because an artifact
reference that cannot be resolved is worse than no reference.
"""

from __future__ import annotations

from typing import Any

from athena.kernel.messages import (
    assistant_message,
    results_message as _base_results_message,
)
from athena.protocol.artifacts import ArtifactRef
from athena.protocol.messages import ArtifactRefBlock, CapabilityResultBlock

__all__ = ["assistant_message_for", "results_message"]


def assistant_message_for(task: Any, response: Any) -> Any:
    """The assistant message carrying a run's final response."""
    return assistant_message(task, response)


def results_message(task, blocks):
    # A visual capability result is durable as a normal result plus a typed
    # artifact reference.  Keeping the image outside the result text avoids
    # putting pixels in the transcript while allowing provider adapters to
    # hydrate a model-visible image input on the next turn.
    expanded = []
    for block in blocks:
        expanded.append(block)
        if not isinstance(block, CapabilityResultBlock):
            continue
        metadata = dict(block.metadata or {})
        raw_ref = metadata.get("artifact_ref")
        if not isinstance(raw_ref, dict) or not str(metadata.get("mime_type", "")).startswith(
            "image/"
        ):
            continue
        uri = str(block.ref_uri or raw_ref.get("uri") or "")
        if not uri:
            continue
        expanded.append(
            ArtifactRefBlock(
                uri=uri,
                ref=ArtifactRef(
                    id=str(raw_ref.get("id") or uri),
                    uri=uri,
                    hash=raw_ref.get("hash"),
                    mime_type=raw_ref.get("mime_type") or metadata.get("mime_type"),
                    size=raw_ref.get("size"),
                    storage_path=raw_ref.get("storage_path"),
                    producer=raw_ref.get("producer"),
                    task_id=raw_ref.get("task_id") or task.id,
                    metadata=raw_ref.get("metadata") or {},
                ),
            )
        )
    return _base_results_message(task, expanded)
