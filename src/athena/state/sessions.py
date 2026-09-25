from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from athena.protocol.artifacts import ArtifactRef
from athena.protocol.events import Event
from athena.protocol.messages import (
    ArtifactRefBlock,
    AudioBlock,
    CapabilityCallBlock,
    CapabilityResultBlock,
    ContentBlock,
    FileRefBlock,
    ImageBlock,
    Message,
    Provenance,
    ReasoningBlock,
    Role,
    SourceType,
    TextBlock,
    TrustClass,
    utcnow,
)
from athena.protocol.models import ToolCallCandidate
from athena.protocol.task_codec import (
    encode_budget,
    encode_capability_policy,
    encode_context_refs,
    encode_criteria,
    encode_delivery,
    encode_model_policy,
    encode_workspace,
)
from athena.protocol.tasks import (
    CapabilityPolicy,
    Criterion,
    ModelPolicy,
    ResourceBudget,
    TaskSpec,
    TaskStatus,
    WorkspaceSpec,
)
from athena.state.database import Database


@dataclass(frozen=True)
class SessionSpec:
    id: str
    parent_id: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=utcnow)


def _serialize_block(block: ContentBlock) -> dict[str, Any]:
    if isinstance(block, TextBlock):
        return {
            "type": "text",
            "text": block.text,
            "provenance": _serialize_provenance(block.provenance) if block.provenance else None,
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
            data["candidate"] = _serialize_candidate(block.candidate)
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


serialize_block = _serialize_block


def _deserialize_block(data: dict[str, Any]) -> ContentBlock:
    btype = data.get("type")
    if btype == "text":
        prov = data.get("provenance")
        return TextBlock(
            text=data.get("text", ""),
            provenance=_deserialize_provenance(prov) if prov else None,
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
            candidate=_deserialize_candidate(data.get("candidate")),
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


def _serialize_candidate(candidate: Any) -> dict[str, Any]:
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


def _deserialize_candidate(data: Any) -> ToolCallCandidate | None:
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


def _serialize_provenance(prov: Provenance) -> dict[str, Any]:
    return {
        "source_type": prov.source_type.value,
        "source_id": prov.source_id,
        "trust": prov.trust.value,
        "scope": prov.scope,
        "created_at": prov.created_at.isoformat() if prov.created_at else None,
    }


def _deserialize_provenance(data: dict[str, Any]) -> Provenance:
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


def _extract_text(blocks: tuple[ContentBlock, ...]) -> str:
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


class SessionRepository:
    def __init__(self, db: Database) -> None:
        self._db = db
        self._current_session_id: str | None = None

    async def create(
        self,
        session_id: str,
        parent_id: str | None = None,
        metadata: dict | None = None,
        *,
        principal_id: str | None = None,
        project_id: str | None = None,
    ) -> str:
        meta = dict(metadata or {})
        if principal_id is not None:
            meta.setdefault("principal_id", principal_id)
        if project_id is not None:
            meta.setdefault("project_id", project_id)
        now = utcnow().isoformat()
        await self._db.execute(
            "INSERT INTO sessions(id, parent_id, created_at, updated_at, metadata, principal_id, project_id) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (session_id, parent_id, now, now, json.dumps(meta), principal_id, project_id),
        )
        self._current_session_id = session_id
        return session_id

    async def create_with_messages(
        self,
        session_id: str,
        messages: list[Message],
        parent_id: str | None = None,
        metadata: dict | None = None,
        *,
        principal_id: str | None = None,
        project_id: str | None = None,
    ) -> str:
        """Atomically create a session and its bounded transcript.

        Causal fork construction must not leave a session row whose messages
        are only partially cloned after a process or append failure.  Session
        and message ownership share the state database, so the transaction
        belongs here rather than in the causal orchestration layer.
        """
        meta = dict(metadata or {})
        if principal_id is not None:
            meta.setdefault("principal_id", principal_id)
        if project_id is not None:
            meta.setdefault("project_id", project_id)
        now = utcnow().isoformat()
        async with self._db.transaction(mode="IMMEDIATE") as db:
            await db.execute_raw(
                "INSERT INTO sessions(id, parent_id, created_at, updated_at, metadata, principal_id, project_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (session_id, parent_id, now, now, json.dumps(meta), principal_id, project_id),
            )
            for ordinal, message in enumerate(messages, start=1):
                blocks_json = json.dumps([_serialize_block(b) for b in message.blocks])
                prov_json = json.dumps(_serialize_provenance(message.provenance))
                meta_json = json.dumps(dict(message.metadata))
                text_content = _extract_text(message.blocks)
                await db.execute_raw(
                    "INSERT INTO messages(id, session_id, role, blocks, text_content, "
                    "created_at, provenance, metadata, session_ordinal) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        message.id,
                        session_id,
                        message.role.value,
                        blocks_json,
                        text_content,
                        message.created_at.isoformat(),
                        prov_json,
                        meta_json,
                        ordinal,
                    ),
                )
        self._current_session_id = session_id
        return session_id

    async def get(self, session_id: str) -> dict | None:
        row = await self._db.fetch_one("SELECT * FROM sessions WHERE id = ?", (session_id,))
        if row is None:
            return None
        if row.get("metadata"):
            row["metadata"] = json.loads(row["metadata"])
        metadata: dict[str, Any] = (
            dict(row["metadata"]) if isinstance(row.get("metadata"), dict) else {}
        )
        if not row.get("principal_id"):
            row["principal_id"] = metadata.get("principal_id")
        if not row.get("project_id"):
            row["project_id"] = metadata.get("project_id")
        return row

    async def list_all(self) -> list[dict]:
        """Return every persisted session in creation order."""
        rows = await self._db.fetch_all("SELECT * FROM sessions ORDER BY created_at ASC, rowid ASC")
        for row in rows:
            if row.get("metadata"):
                row["metadata"] = json.loads(row["metadata"])
            metadata: dict[str, Any] = (
                dict(row["metadata"]) if isinstance(row.get("metadata"), dict) else {}
            )
            if not row.get("principal_id"):
                row["principal_id"] = metadata.get("principal_id")
            if not row.get("project_id"):
                row["project_id"] = metadata.get("project_id")
        return rows

    async def close(self, session_id: str) -> bool:
        """Mark a session closed without deleting its transcript."""
        row = await self.get(session_id)
        if row is None:
            return False
        metadata = dict(row.get("metadata") or {})
        if metadata.get("state") == "closed":
            return True
        now = utcnow().isoformat()
        metadata.update({"state": "closed", "closed_at": now})
        await self._db.execute(
            "UPDATE sessions SET updated_at = ?, metadata = ? WHERE id = ?",
            (now, json.dumps(metadata), session_id),
        )
        if self._current_session_id == session_id:
            self._current_session_id = None
        return True

    async def delete_if_orphaned(self, session_id: str) -> bool:
        """Delete a session created speculatively when it has no owners.

        Causal-fork setup creates a session before the child task can be
        inserted.  If task creation fails, that intermediate session (and its
        copied messages) must not survive as durable state.  This narrow
        operation refuses to delete a session that has acquired any durable
        owner, so it is safe to use during failure cleanup.
        """
        async with self._db.transaction():
            existing = await self._db.fetch_one_raw(
                "SELECT id FROM sessions WHERE id = ?", (session_id,)
            )
            if existing is None:
                return False

            references = (
                ("SELECT 1 FROM sessions WHERE parent_id = ? LIMIT 1",),
                ("SELECT 1 FROM tasks WHERE session_id = ? LIMIT 1",),
                ("SELECT 1 FROM events WHERE session_id = ? LIMIT 1",),
                ("SELECT 1 FROM memories WHERE source_session_id = ? LIMIT 1",),
                ("SELECT 1 FROM provider_usage WHERE session_id = ? LIMIT 1",),
            )
            for (query,) in references:
                if await self._db.fetch_one_raw(query, (session_id,)) is not None:
                    return False

            await self._db.execute_raw("DELETE FROM messages WHERE session_id = ?", (session_id,))
            await self._db.execute_raw("DELETE FROM sessions WHERE id = ?", (session_id,))
            if self._current_session_id == session_id:
                self._current_session_id = None
            return True

    async def append_message(self, message: Message) -> None:
        session_id: str | None = None
        if message.metadata:
            raw = message.metadata.get("session_id")
            if isinstance(raw, str):
                session_id = raw
        if session_id is None:
            session_id = self._current_session_id
        if session_id is None:
            raise ValueError(
                "append_message requires a session_id in metadata or a current session"
            )
        self._current_session_id = session_id
        blocks_json = json.dumps([_serialize_block(b) for b in message.blocks])
        prov_json = json.dumps(_serialize_provenance(message.provenance))
        meta_json = json.dumps(dict(message.metadata))
        text_content = _extract_text(message.blocks)
        await self._db.execute(
            "INSERT INTO messages(id, session_id, role, blocks, text_content, created_at, provenance, metadata) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                message.id,
                session_id,
                message.role.value,
                blocks_json,
                text_content,
                message.created_at.isoformat(),
                prov_json,
                meta_json,
            ),
        )

    async def list_messages(self, session_id: str, limit: int = 100) -> list[Message]:
        rows = await self._db.fetch_all(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY created_at ASC, rowid ASC LIMIT ?",
            (session_id, limit),
        )
        return [_message_from_row(row) for row in rows]

    async def list_recent_messages(self, session_id: str, limit: int = 100) -> list[Message]:
        rows = await self._db.fetch_all(
            "SELECT * FROM ("
            "SELECT rowid AS _message_rowid, * FROM messages WHERE session_id = ? "
            "ORDER BY created_at DESC, rowid DESC LIMIT ?"
            ") ORDER BY created_at ASC, _message_rowid ASC",
            (session_id, limit),
        )
        return [_message_from_row(row) for row in rows]


def _message_from_row(row: dict[str, Any]) -> Message:
    """Decode one persisted message for both chronological list APIs."""
    blocks_data = json.loads(row["blocks"]) if row.get("blocks") else []
    blocks = tuple(_deserialize_block(b) for b in blocks_data)
    prov_data = json.loads(row["provenance"]) if row.get("provenance") else None
    prov = (
        _deserialize_provenance(prov_data)
        if prov_data
        else Provenance(source_type=SourceType.RUNTIME)
    )
    meta = json.loads(row["metadata"]) if row.get("metadata") else {}
    return Message(
        id=row["id"],
        role=Role(row["role"]),
        blocks=blocks,
        created_at=datetime.fromisoformat(row["created_at"]),
        provenance=prov,
        metadata=meta,
    )


def _serialize_workspace(ws: WorkspaceSpec | None) -> str | None:
    return encode_workspace(ws)


def _serialize_criteria(crits: tuple[Criterion, ...]) -> str:
    return encode_criteria(crits)


def _serialize_resource_budget(rb: ResourceBudget) -> str:
    return encode_budget(rb)


def _serialize_model_policy(mp: ModelPolicy) -> str:
    return encode_model_policy(mp)


def _serialize_capability_policy(cp: CapabilityPolicy) -> str:
    return encode_capability_policy(cp)


def _serialize_context_refs(refs: tuple) -> str:
    return encode_context_refs(refs)


def _serialize_delivery(d) -> str | None:
    return encode_delivery(d)


_JSON_FIELDS = (
    "acceptance_criteria",
    "context_refs",
    "workspace",
    "capability_policy",
    "model_policy",
    "resource_budget",
    "delivery",
    "evidence",
    "artifacts",
    "mutations",
    "unresolved",
    "usage",
    "metadata",
)


class TaskRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def create(self, task: TaskSpec) -> None:
        now = utcnow().isoformat()
        await self._db.execute(
            "INSERT INTO tasks("
            "id, session_id, parent_task_id, status, autonomy, objective, "
            "acceptance_criteria, context_refs, workspace, capability_policy, "
            "model_policy, resource_budget, deadline, delivery, "
            "created_at, updated_at, metadata"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                task.id,
                task.session_id,
                task.parent_task_id,
                TaskStatus.CREATED.value,
                "supervised",
                task.objective,
                _serialize_criteria(task.acceptance_criteria),
                _serialize_context_refs(task.context_refs),
                _serialize_workspace(task.workspace),
                _serialize_capability_policy(task.capability_policy),
                _serialize_model_policy(task.model_policy),
                _serialize_resource_budget(task.resource_budget),
                task.deadline.isoformat() if task.deadline else None,
                _serialize_delivery(task.delivery),
                now,
                now,
                json.dumps(dict(task.metadata)),
            ),
        )

    async def transition(self, task_id: str, new_status: TaskStatus) -> None:
        async with self._db.transaction():
            row = await self._db.fetch_one_raw("SELECT status FROM tasks WHERE id = ?", (task_id,))
            if row is None:
                raise KeyError(f"Task not found: {task_id}")
            current = TaskStatus(row["status"])
            allowed = current.legal_transitions()
            if new_status not in allowed:
                raise ValueError(
                    f"Illegal transition {current.value} -> {new_status.value}; "
                    f"allowed: {sorted(s.value for s in allowed)}"
                )
            now = utcnow().isoformat()
            await self._db.execute_raw(
                "UPDATE tasks SET status = ?, updated_at = ? WHERE id = ?",
                (new_status.value, now, task_id),
            )

    async def get(self, task_id: str) -> dict | None:
        row = await self._db.fetch_one("SELECT * FROM tasks WHERE id = ?", (task_id,))
        if row is None:
            return None
        return _decode_task_row(row)

    async def list_for_session(self, session_id: str) -> list[dict]:
        rows = await self._db.fetch_all(
            "SELECT * FROM tasks WHERE session_id = ? ORDER BY created_at ASC",
            (session_id,),
        )
        return [_decode_task_row(row) for row in rows]


def _decode_task_row(row: dict) -> dict:
    for key in _JSON_FIELDS:
        val = row.get(key)
        if val:
            try:
                row[key] = json.loads(val)
            except (TypeError, ValueError):
                pass
    return row


class EventRepository:
    def __init__(self, db: Database) -> None:
        self._db = db

    async def append(self, event: Event) -> None:
        await self._db.execute(
            "INSERT INTO events("
            "id, task_id, session_id, type, sequence, timestamp, schema_version, payload"
            ") VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event.id,
                event.task_id,
                event.session_id,
                event.type,
                event.sequence,
                event.timestamp.isoformat(),
                event.schema_version,
                json.dumps(dict(event.payload)),
            ),
        )

    async def list_after(self, task_id: str, sequence: int) -> list[Event]:
        rows = await self._db.fetch_all(
            "SELECT * FROM events WHERE task_id = ? AND sequence > ? ORDER BY sequence ASC",
            (task_id, sequence),
        )
        result: list[Event] = []
        for row in rows:
            payload = json.loads(row["payload"]) if row.get("payload") else {}
            result.append(
                Event(
                    id=row["id"],
                    type=row["type"],
                    sequence=row["sequence"],
                    timestamp=datetime.fromisoformat(row["timestamp"]),
                    task_id=row.get("task_id"),
                    session_id=row.get("session_id"),
                    schema_version=row.get("schema_version", 1),
                    payload=payload,
                )
            )
        return result


__all__ = [
    "EventRepository",
    "SessionRepository",
    "SessionSpec",
    "TaskRepository",
]
