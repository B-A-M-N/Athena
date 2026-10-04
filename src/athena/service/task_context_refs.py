"""Context-ref attachment conversion for task intake."""

from __future__ import annotations


from athena.protocol.tasks import ContextRef

__all__ = ["context_refs_from_attachments"]


def context_refs_from_attachments(attachments) -> list[ContextRef]:
    """Convert request attachments into canonical context refs."""
    refs: list[ContextRef] = []
    for att in attachments or []:
        if isinstance(att, ContextRef):
            refs.append(att)
        elif hasattr(att, "uri") and hasattr(att, "mime_type"):
            required = getattr(att, "required", True)
            if not isinstance(required, bool):
                raise ValueError("attachment required must be a boolean")
            refs.append(
                ContextRef(
                    kind="artifact",
                    ref=str(att.uri),
                    source_id=getattr(att, "id", None),
                    summary=getattr(att, "producer", None),
                    mime_type=getattr(att, "mime_type", None),
                    required=required,
                )
            )
        elif isinstance(att, dict):
            required = att.get("required", True)
            if not isinstance(required, bool):
                raise ValueError("attachment required must be a boolean")
            refs.append(
                ContextRef(
                    kind=att.get("kind", "artifact"),
                    ref=str(att.get("ref", att.get("uri", "")) or ""),
                    source_id=att.get("source_id"),
                    summary=att.get("summary"),
                    mime_type=att.get("mime_type"),
                    required=required,
                )
            )
    return refs
