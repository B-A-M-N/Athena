"""Audit item 12: explicitly attached context is required by default."""

from __future__ import annotations


import pytest

from athena.context.attachments import process_attachments
from athena.protocol.errors import ContextIntegrityError
from athena.protocol.tasks import ContextRef, TaskSpec


def _task():
    return TaskSpec(id="task-req", objective="use the attachment", session_id="s-req")


async def test_missing_required_attachment_raises_context_integrity_error():
    """A required artifact attachment that cannot be resolved blocks the run."""
    ref = ContextRef(kind="file", ref="/nonexistent/required.txt", required=True)
    with pytest.raises(ContextIntegrityError, match="required attachment unavailable"):
        await process_attachments(
            context_block_store=None,
            artifact_store=None,
            principal_id="user",
            task=_task(),
            attachments=(ref,),
        )


async def test_missing_optional_attachment_produces_mandatory_marker():
    """An optional artifact produces a visible, mandatory failure marker."""
    ref = ContextRef(kind="file", ref="/nonexistent/optional.txt", required=False)
    entries = await process_attachments(
        context_block_store=None,
        artifact_store=None,
        principal_id="user",
        task=_task(),
        attachments=(ref,),
    )
    assert len(entries) == 1
    assert entries[0].mandatory is True
    assert "attachment unavailable" in entries[0].text


async def test_context_ref_defaults_to_required():
    """ContextRef.required defaults to True."""
    assert ContextRef(kind="file", ref="/tmp/x").required is True
