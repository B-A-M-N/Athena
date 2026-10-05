"""ACP adapter (§93 ACP Integration / RESEARCHSPEC "ACP / agent client").

ACP is a client interface around AthenaService. Athena MAY expose itself as an
ACP-servable agent (server side) AND act as an ACP client to other agents; for
v1 we implement the **server** side minimally: accept an inbound ACP request (a
task/objective), convert it to a :class:`TaskSpec`, submit it via
:class:`~athena.tasks.manager.TaskManager`, and stream events/results back in
ACP message envelopes.

There MUST NOT be an ``ACPAgent`` with independent reasoning behavior
(BUILDSPEC §93 / INV-001). This adapter creates a Task and the kernel runs it.
ACP MUST NOT maintain an independent session store (INV-003); it routes session
state exclusively through Athena's :class:`~athena.state.sessions.SessionRepository`.

The transport is intentionally thin: ACP envelope <-> Athena Message/Event.
"""

from __future__ import annotations

import inspect
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import Any, AsyncIterator, Mapping

from athena.api.decoders import (
    decode_budget,
    decode_capability_policy,
    decode_criteria,
    decode_model_policy,
    decode_mutation_mode,
    decode_workspace,
)
from athena.protocol.ids import new_id
from athena.protocol.messages import (
    Message,
    Provenance,
    SourceType,
    TrustClass,
    utcnow,
)
from athena.protocol.task_codec import TaskCodecError
from athena.protocol.tasks import (
    AutonomyLevel,
    CapabilityPolicy,
    DeliverySpec,
    PAUSED_STATUSES,
    MutationMode,
    NetworkPolicy,
    TaskSpec,
    TaskStatus,
)

# ---------------------------------------------------------------------------
# Lightweight ACP envelope model (server side). The ACP wire protocol is thin
# here so we model the minimum we must accept and emit.
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ACPRequest:
    """An inbound ACP task/objective request (maps to a TaskSpec)."""

    objective: str
    session_id: str | None = None
    task_id: str | None = None
    parent_session_id: str | None = None
    user: str | None = None
    metadata: Mapping[str, Any] = field(default_factory=dict)
    capability_policy: Mapping[str, Any] | None = None
    model_policy: Mapping[str, Any] | None = None
    resource_budget: Mapping[str, Any] | None = None
    workspace: Mapping[str, Any] | None = None
    deadline: str | None = None
    delivery: Mapping[str, Any] | None = None
    autonomy: str | None = None
    mutation_mode: str | None = None
    acceptance_criteria: Any = ()


@dataclass(frozen=True)
class ACPEvent:
    """An outbound ACP event envelope."""

    type: str
    task_id: str
    payload: Mapping[str, Any] = field(default_factory=dict)
    session_id: str | None = None
    seq: int = 0


# ACP event type tokens.
EV_TASK_ACCEPTED = "task.accepted"
EV_TASK_STARTED = "task.started"
EV_TASK_MESSAGE = "task.message"
EV_TASK_FINISHED = "task.finished"
EV_TASK_ERROR = "task.error"

_STATUS_TO_ACP_ENV: dict[str, str] = {
    status.value: (
        EV_TASK_ERROR
        if status in {TaskStatus.FAILED, TaskStatus.CANCELLED}
        else EV_TASK_FINISHED
        if status in {TaskStatus.COMPLETE, TaskStatus.PARTIAL}
        else EV_TASK_MESSAGE
        if status in PAUSED_STATUSES
        else EV_TASK_STARTED
    )
    for status in TaskStatus
}
# Preserve the typed Athena outcome rather than projecting every terminal
# envelope onto a boolean success vocabulary.
_STATUS_TO_ACP_PAYLOAD_STATUS = {
    TaskStatus.COMPLETE.value: "completed",
    TaskStatus.PARTIAL.value: "partial",
    TaskStatus.FAILED.value: "failed",
    TaskStatus.CANCELLED.value: "cancelled",
}
_SUCCESS_FINAL_EVENTS = frozenset({"TaskCompleted", "TaskPartial"})
_ERROR_FINAL_EVENTS = frozenset({"TaskFailed", "TaskCancelled"})
_SUCCESS_STATUS_BY_EVENT = {"TaskCompleted": "completed", "TaskPartial": "partial"}
_ERROR_STATUS_BY_EVENT = {"TaskFailed": "failed", "TaskCancelled": "cancelled"}
_PAUSED_EVENT_TYPES = frozenset(
    {
        "ApprovalRequested",
        "TaskStateChanged",
        "TaskBlocked",
        "TaskInterrupted",
        "TaskRecoveryRequired",
    }
)


class ACPAdapter:
    """Thin ACP server-side transport around Athena task/session services.

    It depends on a :class:`~athena.tasks.manager.TaskManager` (for Task intake)
    and a SessionRepository (INV-003). It never owns a session store or a
    reasoning loop.
    """

    def __init__(
        self,
        task_manager: Any,
        sessions: Any,
        *,
        service: Any = None,
        event_store: Any = None,
        admission: Any = None,
        principal_id: str | None = None,
        stream_poll_interval: float = 0.25,
        stream_timeout: float = 60.0,
    ) -> None:
        self.task_manager = task_manager
        self.sessions = sessions
        self.service = service
        self.event_store = event_store
        self._admission = admission
        self._principal_id = principal_id
        self._stream_interval = stream_poll_interval
        self._stream_timeout = stream_timeout

    # ------------------------------------------------------------------ #
    # Inbound: ACP request -> TaskSpec -> TaskManager
    # ------------------------------------------------------------------ #
    def to_task_spec(self, request: ACPRequest) -> TaskSpec:
        """Translate an ACP request into a TaskSpec (no loop, no execution).

        Inbound policy fields are mapped into the TaskSpec so a request can
        never silently escalate to a permissive default: when an ACP client
        leaves policy unspecified, the request is defaulted to SAFE (supervised
        autonomy, an explicit deny-all capability ceiling, and a scoped
        workspace). An explicitly supplied empty mapping retains the shared
        policy meaning of unrestricted and must therefore be deliberate.
        """
        task_id = request.task_id or new_id("task")
        session_id = request.session_id
        workspace = decode_workspace(
            request.workspace,
            id_fallback=new_id("ws"),
            network_default=NetworkPolicy.DENY,
        )
        capability = decode_capability_policy(request.capability_policy)
        if request.capability_policy is None:
            # ``allow=()`` means unrestricted in the shared policy contract.
            # An omitted ACP policy is different from an explicit empty
            # mapping: remote callers get a deny-all capability ceiling until
            # they present one deliberately.
            capability = CapabilityPolicy(deny=("*",))
        autonomy = _map_autonomy(request.autonomy)
        model_policy = decode_model_policy(request.model_policy)
        mutation_mode = decode_mutation_mode(request.mutation_mode)
        if mutation_mode is not None and workspace is not None:
            if (
                workspace.mutation_mode is not MutationMode.DIRECT
                and workspace.mutation_mode is not mutation_mode
            ):
                raise ValueError("ACP mutation_mode conflicts with workspace mutation_mode")
            workspace = replace(workspace, mutation_mode=mutation_mode)
        return TaskSpec(
            id=task_id,
            objective=request.objective,
            session_id=session_id,
            acceptance_criteria=decode_criteria(request.acceptance_criteria),
            context_refs=(),
            workspace=workspace,
            capability_policy=capability,
            model_policy=model_policy,
            resource_budget=decode_budget(request.resource_budget),
            deadline=_parse_deadline(request.deadline),
            delivery=_map_delivery(request.delivery),
            metadata={
                "origin": "acp",
                **({"autonomy": autonomy} if autonomy is not None else {}),
                **dict(request.metadata),
            },
        )

    async def submit(self, request: ACPRequest) -> ACPEvent:
        """Convert, create and enqueue the Task, then emit an accepted event.

        Session authority stays with Athena: we hand the session id through to
        the TaskSpec and never open our own store (INV-003). If an inbound
        request names no session, one is allocated by the caller-provided
        session service before submission.

        The task id is decided once here (``request.task_id`` or a fresh id) so
        the Task belongs to a single stable identity.
        """
        task_id = request.task_id or new_id("task")
        if self.service is None and self._admission is None:
            raise RuntimeError(
                "ACPAdapter requires the AthenaService intake (or legacy admission callback)"
            )
        # Decode the mapping-form policy before admission. A provisional
        # typed TaskSpec lets the service validate the actual requested model
        # roles before ACP allocates a session or persists a Task.
        provisional = self.to_task_spec(
            replace(request, task_id=task_id, session_id=request.session_id)
        )
        if self.service is not None:
            spec = await self.service.submit_spec(provisional, user_request=request, wait=False)
            session_id = spec.session_id
        else:
            admitted = self._admission(provisional)
            if inspect.isawaitable(admitted):
                await admitted
            session_id = request.session_id or await self._ensure_session(request)
            spec = self.to_task_spec(
                replace(
                    request,
                    session_id=session_id,
                    task_id=task_id,
                )
            )
            await self.task_manager.create(spec)
            await self.task_manager.enqueue(spec.id)
        return self._event(
            EV_TASK_ACCEPTED, spec.id, {"task_id": spec.id, "session_id": session_id}
        )

    # ------------------------------------------------------------------ #
    # Outbound: Athena Task/Event -> ACP envelope
    # ------------------------------------------------------------------ #
    def task_event_to_acp(self, task: Any, status: Any) -> ACPEvent:
        """Map an Athena task/event to an ACP event envelope."""
        status_str = (
            getattr(status, "value", getattr(status, "name", None)) if status is not None else None
        )
        type_ = _STATUS_TO_ACP_ENV.get(status_str or "", EV_TASK_STARTED)
        task_id = _task_id_of(task)
        payload: dict[str, Any] = {"task_id": task_id}
        if status_str in _STATUS_TO_ACP_PAYLOAD_STATUS:
            payload["status"] = _STATUS_TO_ACP_PAYLOAD_STATUS[status_str]
        elif status_str in {status.value for status in PAUSED_STATUSES}:
            payload["lifecycle"] = "paused"
        return ACPEvent(
            type=type_,
            task_id=task_id,
            payload=payload,
            seq=0,
        )

    def message_to_acp(self, message: Message) -> ACPEvent:
        """Translate an Athena session Message into an ACP message event."""
        return ACPEvent(
            type=EV_TASK_MESSAGE,
            task_id=str(message.metadata.get("task_id") or ""),
            payload={"text": message.text(), "role": message.role.value},
            session_id=message.metadata.get("session_id"),
            seq=0,
        )

    async def stream(self, task_id: str, *, after_sequence: int = 0) -> AsyncIterator[ACPEvent]:
        """Stream the ACP view of a task by projecting the canonical stream.

        The canonical task event stream (TaskAPI.stream_events) owns the
        lifecycle: it replays from the cursor, follows live appends, and ends
        only when the task reaches a terminal status. ACP projects each
        canonical event into its wire envelope and does not impose its own
        timeout/terminal semantics, so a long-running task cannot look like
        its stream simply ended.
        """
        if int(after_sequence) <= 0:
            # This is a transport convenience marker, not a durable event.
            # Reconnected consumers resume strictly from their durable cursor
            # and must not receive a second synthetic lifecycle event.
            yield self._event(EV_TASK_STARTED, task_id, {"task_id": task_id})
        if self.service is None:
            # Legacy direct-store path: project the event store directly
            # while the task is nonterminal (no synthetic timeout end).
            last_seq = max(0, int(after_sequence))
            done = False
            while not done:
                if self.event_store is not None:
                    try:
                        events = await self.event_store.list_for_task(task_id, last_seq)
                    except Exception:
                        events = []
                    for ev in events:
                        if ev.sequence > last_seq:
                            last_seq = ev.sequence
                        event = _event_from_athena_event(ev, task_id)
                        yield event
                        if event.type in {EV_TASK_FINISHED, EV_TASK_ERROR}:
                            done = True
                if not done:
                    await _sleep(self._stream_interval)
            return
        async for ev in self.service.stream_events(task_id, after_sequence=max(0, int(after_sequence))):
            event = _event_from_athena_event(ev, task_id)
            yield event

    # ------------------------------------------------------------------ #
    # Internal
    # ------------------------------------------------------------------ #
    async def _ensure_session(self, request: ACPRequest) -> str:
        if self.sessions is None:
            raise RuntimeError("no session service configured for ACP")
        session_id = new_id("session")
        kwargs: dict[str, Any] = {
            "parent_id": request.parent_session_id,
            "metadata": {"origin": "acp"},
        }
        if self._principal_id:
            kwargs["principal_id"] = self._principal_id
        await self.sessions.create(session_id, **kwargs)
        return session_id

    async def _session_id_for_task(self, task_id: str) -> str | None:
        """Resolve the session that owns a task (P1-43).

        SessionRepository.list_messages keys on the session id, not the task id.
        We look the task up and use its session so messages are fetched for the
        owning session rather than a non-existent task-keyed store.
        """
        get = getattr(self.task_manager, "get", None)
        if get is None:
            return None
        try:
            task = await get(task_id)
        except Exception:
            return None
        return getattr(task, "session_id", None) or getattr(task, "parent_session_id", None)

    def _event(self, type_: str, task_id: str, payload: Mapping[str, Any]) -> ACPEvent:
        return ACPEvent(
            type=type_,
            task_id=task_id,
            payload=dict(payload),
            session_id=(dict(payload) or {}).get("session_id"),
            seq=0,
        )


def _task_id_of(task: Any) -> str:
    """Extract an id from a Task/object/dict for ACP envelopes."""
    if isinstance(task, dict):
        return str(task.get("id") or task.get("task_id") or "")
    return str(getattr(task, "id", "") or getattr(task, "task_id", "") or "")


def _map_autonomy(raw: str | None) -> str | None:
    """Map an explicit ACP autonomy boundary without inventing a default."""
    if raw is None:
        return None
    value = raw.lower()
    try:
        return AutonomyLevel(value).value
    except ValueError as exc:
        raise TaskCodecError(
            f"invalid autonomy: {raw!r}; expected one of "
            f"{[member.value for member in AutonomyLevel]}"
        ) from exc


def _map_delivery(raw: Mapping[str, Any] | None) -> DeliverySpec | None:
    if raw is None or not raw.get("channel"):
        return None
    return DeliverySpec(
        channel=str(raw.get("channel")),
        destination=raw.get("destination"),
    )


def _parse_deadline(value: str | None) -> datetime | None:
    if value is None or value == "":
        return None
    try:
        dt = datetime.fromisoformat(value)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except (TypeError, ValueError) as exc:
        raise TaskCodecError(f"invalid deadline: {value!r}; expected ISO-8601 datetime") from exc


def _event_type_of(ev: Any) -> str:
    return str(getattr(ev, "type", "") or "")


def _event_from_athena_event(ev: Any, task_id: str) -> ACPEvent:
    """Map an Athena Event onto an ACP lifecycle envelope.

    Only canonical final events close the stream.  Resumable statuses are
    explicit typed status messages so an ACP consumer can observe the pause
    without incorrectly treating it as terminal failure.
    """
    ev_type = _event_type_of(ev)
    if ev_type in _SUCCESS_FINAL_EVENTS:
        type_ = EV_TASK_FINISHED
    elif ev_type in _ERROR_FINAL_EVENTS:
        type_ = EV_TASK_ERROR
    elif ev_type in _PAUSED_EVENT_TYPES:
        type_ = EV_TASK_MESSAGE
    elif ev_type in ("TaskStarted", "TaskQueued"):
        type_ = EV_TASK_STARTED
    else:
        type_ = EV_TASK_MESSAGE
    payload = dict(getattr(ev, "payload", None) or {})
    payload["task_id"] = task_id
    payload["athena_event"] = ev_type
    if ev_type in _SUCCESS_STATUS_BY_EVENT:
        payload["status"] = _SUCCESS_STATUS_BY_EVENT[ev_type]
    elif ev_type in _ERROR_STATUS_BY_EVENT:
        payload["status"] = _ERROR_STATUS_BY_EVENT[ev_type]
    elif ev_type in _PAUSED_EVENT_TYPES:
        payload["lifecycle"] = "paused"
    return ACPEvent(
        type=type_,
        task_id=task_id,
        payload=payload,
        session_id=getattr(ev, "session_id", None),
        seq=int(getattr(ev, "sequence", 0) or 0),
    )


async def _safe_await(coro: Any, *args: Any) -> Any:
    try:
        value = coro(*args)
        if hasattr(value, "__await__"):
            return await value
        return value
    except Exception:
        return None


async def _sleep(seconds: float) -> None:
    import asyncio

    await asyncio.sleep(seconds)


def build_acp_provenance() -> Provenance:
    """Provenance for messages injected on behalf of an ACP client."""
    return Provenance(
        source_type=SourceType.RUNTIME,
        trust=TrustClass.AGENT_CURATED,
        scope="acp",
        created_at=utcnow(),
    )


__all__ = [
    "ACPAdapter",
    "ACPRequest",
    "ACPEvent",
    "build_acp_provenance",
    "EV_TASK_ACCEPTED",
    "EV_TASK_STARTED",
    "EV_TASK_MESSAGE",
    "EV_TASK_FINISHED",
    "EV_TASK_ERROR",
]
