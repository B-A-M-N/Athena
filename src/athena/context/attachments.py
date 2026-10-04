"""Turning task attachments into compiled-context entries.

Split out of :class:`~athena.context.compiler.ContextCompiler` at a real
ownership boundary: the compiler owns assembling and budgeting a context; this
module owns normalizing whatever shape a caller attached into context entries.

Three attachment shapes have to normalize to the same thing, and accepting
only one of them is how attachments silently go missing:

* a ``ContentBlock`` is already context, so it is wrapped directly;
* a ``dict`` with ``kind``/``ref`` is rebuilt into a canonical ``ContextRef``
  and then re-processed through the same path, so there is exactly one
  canonical handling of a ref rather than two that can drift;
* anything exposing ``kind``/``ref`` is treated as a ref and mapped to a block
  by kind *or* mime type, so a ref declared only as ``image/png`` is still
  recognized as an image.

Two behaviours are deliberate:

* a resolution failure becomes a **visible entry** stating the attachment was
  unavailable, rather than being swallowed (P1-24). A silently dropped
  attachment is a task that proceeds without context the caller believed it
  supplied.
* attachments are ``mandatory=True``: unlike retrieved memory or skills, the
  caller explicitly supplied these, so they are not droppable under budget
  pressure. Their trust is ``USER_CONTENT``, not curated, and the provenance
  records that.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from athena.context.contracts import ContextEntry as _Entry
from athena.context.provenance import prov
from athena.context.selection import estimate_tokens
from athena.protocol.errors import ContextIntegrityError
from athena.protocol.messages import (
    ContentBlock,
    Role,
    SourceType,
    TextBlock,
    TrustClass,
)
from athena.protocol.tasks import TaskSpec

def required_file_check(ref_uri: str) -> bool:
    """Return True for an existing file (already readable), False for a virtual URI."""
    import os
    if not os.path.isabs(ref_uri):
        return False
    return not os.path.exists(ref_uri)


__all__ = ["process_attachments"]


async def process_attachments(
    context_block_store: Any,
    artifact_store: Any,
    principal_id: str,
    task: TaskSpec,
    attachments: Sequence[Any],
) -> list[_Entry]:
    """Normalize every supplied attachment into a context entry."""
    entries: list[_Entry] = []
    for att in attachments or []:
        if isinstance(att, ContentBlock):
            # Already a content block - wrap as entry
            text = getattr(att, "text", "") or f"[{att.type}]"
            entries.append(
                _Entry(
                    name=f"attachment:{att.type}",
                    text=text,
                    tokens=estimate_tokens(text),
                    role=Role.USER,
                    category="attachment",
                    trust=TrustClass.USER_CONTENT,
                    mandatory=True,
                    provenance=prov(
                        SourceType.USER, trust=TrustClass.USER_CONTENT, scope="attachment"
                    ),
                    blocks=(att,),
                )
            )
        elif isinstance(att, dict):
            from athena.protocol.tasks import ContextRef

            att = ContextRef(
                kind=str(att.get("kind", "file")),
                ref=str(att.get("ref", att.get("uri", ""))),
                source_id=att.get("source_id"),
                summary=att.get("summary"),
                mime_type=att.get("mime_type"),
            )
            # Fall through to the same canonical ContextRef handling.
            entries.extend(
                await process_attachments(
                    context_block_store, artifact_store, principal_id, task, (att,)
                )
            )
        elif hasattr(att, "kind") and hasattr(att, "ref"):
            # ContextRef or similar — normalize into canonical blocks.
            from athena.protocol.messages import (
                AudioBlock,
                FileRefBlock,
                ImageBlock,
            )

            def _block_for(kind: str, uri: str, mime: str | None):
                if kind == "image" or (mime and mime.startswith("image/")):
                    return ImageBlock(type="image", data_path=uri, mime_type=mime)
                if kind == "audio" or (mime and mime.startswith("audio/")):
                    return AudioBlock(type="audio", data_path=uri, mime_type=mime)
                return FileRefBlock(type="file_ref", uri=uri, mime_type=mime)

            block: ContentBlock | None = None
            ref_uri = str(getattr(att, "ref", "") or "")
            mime = getattr(att, "mime_type", None)
            try:
                if att.kind == "context_block" and context_block_store is not None:
                    block_record = await context_block_store.get(
                        ref_uri, scope="task", scope_id=task.id
                    )
                    if block_record is None:
                        visible = await context_block_store.list(
                            scopes=[
                                ("task", task.id),
                                *([("session", task.session_id)] if task.session_id else []),
                                *([("project", task.workspace.id)] if task.workspace else []),
                                ("user", principal_id),
                                ("global", "global"),
                            ],
                            attached_only=True,
                            limit=64,
                        )
                        block_record = next((item for item in visible if item.id == ref_uri), None)
                    if block_record is not None:
                        ref_uri = block_record.id
                        block = TextBlock(
                            type="text",
                            text=block_record.bounded_content(),
                            provenance=block_record.effective_provenance,
                        )
                    else:
                        raise ValueError(f"context block not visible: {ref_uri}")
                if att.kind == "artifact" and artifact_store is not None:
                    from athena.protocol.artifacts import ArtifactRef
                    from athena.protocol.messages import ArtifactRefBlock

                    ref = att.ref if isinstance(att.ref, ArtifactRef) else None
                    if ref is None:
                        from athena.protocol.artifacts import parse_artifact_uri

                        if parse_artifact_uri(ref_uri) is not None:
                            snapshot = await artifact_store.load(ref_uri)
                            parsed = parse_artifact_uri(ref_uri)
                            assert parsed is not None
                            ref = ArtifactRef(
                                id=getattr(att, "source_id", None) or parsed[1],
                                uri=ref_uri,
                                hash=parsed[1] if parsed[0] == "sha256" else None,
                                mime_type=mime or "application/octet-stream",
                                size=len(snapshot),
                            )
                    if ref is not None:
                        await artifact_store.load(ref)  # verify readable
                        mime = ref.mime_type or mime or "application/octet-stream"
                        block = ArtifactRefBlock(type="artifact_ref", uri=ref.uri, ref=ref)
                        ref_uri = ref.uri
                if block is None:
                    if att.kind == "file" and required_file_check(ref_uri):
                        raise FileNotFoundError(f"file not found: {ref_uri}")
                    # file/session/task refs become explicit file_ref blocks
                    block = _block_for(att.kind, str(ref_uri), mime)
            except Exception as exc:
                required = bool(getattr(att, "required", True))
                if required:
                    raise ContextIntegrityError(
                        f"required attachment unavailable: {att.kind} {ref_uri}",
                        cause=exc,
                    ) from exc
                # Optional attachment absence is still an explicit marker so the
                # model knows expected context was not available.
                entries.append(
                    _Entry(
                        name=f"attachment:error:{ref_uri[:40]}",
                        text=f"[attachment unavailable: {att.kind} {ref_uri} ({exc})]",
                        tokens=16,
                        role=Role.USER,
                        category="attachment",
                        trust=TrustClass.USER_CONTENT,
                        mandatory=True,
                        provenance=prov(
                            SourceType.USER, trust=TrustClass.USER_CONTENT, scope="attachment"
                        ),
                    )
                )
                continue
            if block is None:
                continue
            entries.append(
                _Entry(
                    name=f"attachment:{block.type}",
                    text=f"[{block.type}: {ref_uri}]",
                    tokens=estimate_tokens(str(ref_uri)),
                    role=Role.USER,
                    category="attachment",
                    trust=TrustClass.USER_CONTENT,
                    mandatory=True,
                    provenance=prov(
                        SourceType.USER, trust=TrustClass.USER_CONTENT, scope="attachment"
                    ),
                    blocks=(block,),
                )
            )
    return entries
