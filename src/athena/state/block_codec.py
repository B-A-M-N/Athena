"""Durable codec for message content blocks.

Split out of :mod:`athena.state.sessions` at a real ownership boundary: the
session/task/event repositories own rows and transactions; this module owns
turning a ``ContentBlock`` into JSON and back.

Serialization must be total and round-trip exact, because a session transcript
has to survive a restart without losing or reinterpreting content. Three
choices carry that guarantee:

* every block type has an explicit branch, and an unrecognised block degrades
  to ``{"type": <its own type>}`` rather than raising -- a newer block written
  by another component must not make an older reader unable to load the
  transcript at all;
* ``provenance`` is only written when present, so an ordinary message does not
  carry a null provenance field that would later be mistaken for a real
  (unattributed) one;
* candidate sub-payloads and artifact refs are serialized structurally rather
  than via ``asdict``, so the on-disk shape is owned here instead of drifting
  with the dataclasses.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from athena.protocol.models import ToolCallCandidate
from athena.protocol.messages import (
    ArtifactRef,
    ArtifactRefBlock,
    AudioBlock,
    CapabilityCallBlock,
    CapabilityResultBlock,
    ContentBlock,
    FileRefBlock,
    ImageBlock,
    Provenance,
    ReasoningBlock,
    SourceType,
    TextBlock,
    TrustClass,
)

__all__ = [
    "deserialize_block",
    "deserialize_candidate",
    "deserialize_provenance",
    "extract_text",
    "serialize_block",
    "serialize_candidate",
    "serialize_provenance",
]


def serialize_block(block: ContentBlock) -> dict[str, Any]:
    if isinstance(block, TextBlock):
        return {
            "type": "text",
            "text": block.text,
            "provenance": serialize_provenance(block.provenance) if block.provenance else None,
        }
    if isinstance(block, ReasoningBlock):
        return {"type": "reasoning", "text": block.text}
    if isinstance(block, ImageBlock):
        return {"type": "image", "data_path": block.data_path, "mime_type": block.mime_type}
    if isinstance(block, AudioBlock):
        return {"type": "audio", "data_path": block.data_path, "mime_type": block.mime_type}
    if FileRefBlock is not None and isinstance(block, FileRefBlock):
        return {"type": "file_ref", "uri": block.uri, "mime_type": block.mime_type}
    if isinstance(block, ArtifactRefBlock):
        ref = block.ref
        return {
            "type": "artifact_ref",
            "uri": block.uri,
            "ref": {
                "id": ref.id,
                "uri": ref.uri,
                "hash": ref.hash,
                "mime_type": ref.mime_type,
                "size": ref.size,
                "storage_path": ref.storage_path,
                "producer": ref.producer,
                "task_id": ref.task_id,
                "metadata": dict(ref.metadata),
            }
            if ref is not None
            else None,
        }
    if isinstance(block, CapabilityCallBlock):
        data = {
            "type": "capability_call",
            "call_id": block.call_id,
            "capability_id": block.capability_id,
            "arguments": dict(block.arguments),
        }
        if block.candidate is not None:
            data["candidate"] = serialize_candidate(block.candidate)
        return data
    if isinstance(block, CapabilityResultBlock):
        return {
            "type": "capability_result",
            "call_id": block.call_id,
            "capability_id": block.capability_id,
            "ok": block.ok,
            "output": block.output,
            "error": block.error,
            "metadata": dict(block.metadata),
            "ref_uri": block.ref_uri,
        }
    return {"type": getattr(block, "type", "unknown")}


def deserialize_block(data: dict[str, Any]) -> ContentBlock:
    btype = data.get("type")
    if btype == "text":
        prov = data.get("provenance")
        return TextBlock(
            text=data.get("text", ""),
            provenance=deserialize_provenance(prov) if prov else None,
        )
    if btype == "reasoning":
        return ReasoningBlock(text=data.get("text", ""))
    if btype == "image":
        return ImageBlock(data_path=data.get("data_path"), mime_type=data.get("mime_type"))
    if btype == "audio":
        return AudioBlock(data_path=data.get("data_path"), mime_type=data.get("mime_type"))
    if btype == "file_ref":
        return FileRefBlock(uri=data.get("uri", ""), mime_type=data.get("mime_type"))
    if btype == "artifact_ref":
        ref_data = data.get("ref")
        ref = None
        if ref_data:
            ref = ArtifactRef(
                id=ref_data.get("id", ""),
                uri=ref_data.get("uri", ""),
                hash=ref_data.get("hash"),
                mime_type=ref_data.get("mime_type"),
                size=ref_data.get("size"),
                storage_path=ref_data.get("storage_path"),
                producer=ref_data.get("producer"),
                task_id=ref_data.get("task_id"),
                metadata=ref_data.get("metadata") or {},
            )
        return ArtifactRefBlock(uri=data.get("uri", ""), ref=ref)
    if btype == "capability_call":
        return CapabilityCallBlock(
            call_id=data.get("call_id", ""),
            capability_id=data.get("capability_id", ""),
            arguments=data.get("arguments") or {},
            candidate=deserialize_candidate(data.get("candidate")),
        )
    if btype == "capability_result":
        return CapabilityResultBlock(
            call_id=data.get("call_id", ""),
            capability_id=data.get("capability_id", ""),
            ok=data.get("ok", True),
            output=data.get("output", ""),
            error=data.get("error"),
            metadata=data.get("metadata") or {},
            ref_uri=data.get("ref_uri"),
        )
    raise ValueError(f"Unknown block type: {btype!r}")


def serialize_candidate(candidate: Any) -> dict[str, Any]:
    if isinstance(candidate, ToolCallCandidate):
        return {
            "call_id": candidate.call_id,
            "capability_id": candidate.capability_id,
            "raw_arguments": candidate.raw_arguments,
            "parsed_arguments": candidate.parsed_arguments,
            "completion_state": candidate.completion_state,
            "provider_profile_id": candidate.provider_profile_id,
            "model_id": candidate.model_id,
            "provider_metadata": dict(candidate.provider_metadata),
        }
    if isinstance(candidate, dict):
        return dict(candidate)
    raise TypeError(f"unsupported tool-call candidate: {type(candidate)!r}")


def deserialize_candidate(data: Any) -> ToolCallCandidate | None:
    if not isinstance(data, dict):
        return None
    parsed = data.get("parsed_arguments")
    return ToolCallCandidate(
        call_id=str(data.get("call_id") or ""),
        capability_id=str(data.get("capability_id") or ""),
        raw_arguments=str(data.get("raw_arguments") or ""),
        parsed_arguments=parsed if isinstance(parsed, dict) else None,
        completion_state=str(data.get("completion_state") or "CLEAN"),
        provider_profile_id=data.get("provider_profile_id"),
        model_id=data.get("model_id"),
        provider_metadata=dict(data.get("provider_metadata") or {}),
    )


def serialize_provenance(prov: Provenance) -> dict[str, Any]:
    return {
        "source_type": prov.source_type.value,
        "source_id": prov.source_id,
        "trust": prov.trust.value,
        "scope": prov.scope,
        "created_at": prov.created_at.isoformat() if prov.created_at else None,
    }


def deserialize_provenance(data: dict[str, Any]) -> Provenance:
    # ``trust`` must come back as a TrustClass member: JSON round-trips lose
    # the enum, and the serializer calls ``.value`` on it. Fork transcript
    # cloning re-appends deserialized messages, so a plain str here made any
    # fork of a session with persisted messages crash on append.
    trust = data.get("trust", "agent_curated")
    return Provenance(
        source_type=SourceType(data.get("source_type", "runtime")),
        source_id=data.get("source_id"),
        trust=TrustClass(trust),
        scope=data.get("scope"),
        created_at=datetime.fromisoformat(data["created_at"]) if data.get("created_at") else None,
    )


def extract_text(blocks: tuple[ContentBlock, ...]) -> str:
    parts: list[str] = []
    for b in blocks:
        if isinstance(b, (TextBlock, ReasoningBlock)):
            if b.text:
                parts.append(b.text)
        elif isinstance(b, CapabilityResultBlock):
            if b.output:
                parts.append(b.output)
        elif isinstance(b, CapabilityCallBlock) and b.capability_id:
            parts.append(b.capability_id)
    return "\n".join(parts)
