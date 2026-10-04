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


# --- Audit A-02/A-03: required preservation + file containment -------------

def test_context_refs_from_attachments_preserves_optional():
    from athena.service.task_context_refs import context_refs_from_attachments

    refs = context_refs_from_attachments(
        [
            {"kind": "file", "ref": "notes.md", "required": False},
            {"kind": "artifact", "ref": "sha256:abc", "required": True},
        ]
    )
    assert [r.required for r in refs] == [False, True]


def test_context_refs_rejects_non_bool_required():
    from athena.service.task_context_refs import context_refs_from_attachments

    with pytest.raises(ValueError, match="required must be a boolean"):
        context_refs_from_attachments([{"kind": "file", "ref": "x", "required": "false"}])


async def test_intake_dict_optional_survives_attachments_processing():
    from athena.service.task_context_refs import context_refs_from_attachments

    refs = context_refs_from_attachments(
        [{"kind": "file", "ref": "missing.md", "required": False}]
    )
    entries = await process_attachments(
        context_block_store=None,
        artifact_store=None,
        principal_id="user",
        task=_task(),
        attachments=tuple(refs),
    )
    assert len(entries) == 1
    assert "attachment unavailable" in entries[0].text


async def test_required_relative_file_without_workspace_raises():
    ref = ContextRef(kind="file", ref="relative/notes.md", required=True)
    with pytest.raises(ContextIntegrityError, match="required attachment unavailable"):
        await process_attachments(
            context_block_store=None,
            artifact_store=None,
            principal_id="user",
            task=_task(),
            attachments=(ref,),
        )


async def test_required_file_inside_workspace_resolves(tmp_path):
    from athena.protocol.tasks import WorkspaceSpec

    (tmp_path / "notes.md").write_text("hello")
    task = TaskSpec(
        id="t-file",
        objective="read notes",
        workspace=WorkspaceSpec(id="ws", root=str(tmp_path)),
    )
    ref = ContextRef(kind="file", ref="notes.md", required=True)
    entries = await process_attachments(
        context_block_store=None,
        artifact_store=None,
        principal_id="user",
        task=task,
        attachments=(ref,),
    )
    assert len(entries) == 1
    assert "file_ref" in entries[0].name


async def test_required_file_escape_is_rejected(tmp_path):
    from athena.protocol.tasks import WorkspaceSpec

    (tmp_path / "ws").mkdir()
    outside = tmp_path / "escape-target.txt"
    outside.write_text("secret")
    task = TaskSpec(
        id="t-escape",
        objective="read",
        workspace=WorkspaceSpec(id="ws", root=str(tmp_path / "ws")),
        metadata={},
    )
    ref = ContextRef(kind="file", ref="../escape-target.txt", required=True)
    with pytest.raises(ContextIntegrityError, match="required attachment unavailable"):
        await process_attachments(
            context_block_store=None,
            artifact_store=None,
            principal_id="user",
            task=task,
            attachments=(ref,),
        )


async def test_directory_as_required_file_is_rejected(tmp_path):
    from athena.protocol.tasks import WorkspaceSpec

    task = TaskSpec(
        id="t-dir",
        objective="read",
        workspace=WorkspaceSpec(id="ws", root=str(tmp_path)),
    )
    ref = ContextRef(kind="file", ref=".", required=True)
    with pytest.raises(ContextIntegrityError, match="required attachment unavailable"):
        await process_attachments(
            context_block_store=None,
            artifact_store=None,
            principal_id="user",
            task=task,
            attachments=(ref,),
        )
