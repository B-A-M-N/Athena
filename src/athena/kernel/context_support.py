"""Context compilation and evidence projection for the reasoning kernel."""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Awaitable, Callable

from athena.kernel.adaptive_gate import project_adaptive_decision
from athena.protocol.errors import ContextIntegrityError
from athena.protocol.messages import Message

__all__ = ["ContextSupport"]


class ContextSupport:
    """Load canonical transcript, compile context, and emit context evidence."""

    def __init__(
        self,
        *,
        compiler: Any,
        messages: Any,
        runs: dict[str, Any],
        emit: Callable[..., Awaitable[None]],
        recovery_hint: Callable[[Any], dict[str, Any]],
        generated_recovery_hint: Callable[[Any], dict[str, Any]],
        textable_messages: Callable[[list[Message]], list[Message]],
    ) -> None:
        self._compiler = compiler
        self._messages = messages
        self._runs = runs
        self._emit = emit
        self._recovery_hint = recovery_hint
        self._generated_recovery_hint = generated_recovery_hint
        self._textable_messages = textable_messages

    async def compile(self, task: Any, *, context_window: int | None = None) -> Any:
        context_task = self._with_recovery_context(task)
        recent = await self._load_recent(task)
        compiled = await self._compiler.compile(
            context_task,
            recent_messages=self._textable_messages(recent),
            workspace=context_task.workspace.root if context_task.workspace else None,
            context_window=context_window,
        )
        await self._emit_context_evidence(task, compiled)
        return compiled

    def _with_recovery_context(self, task: Any) -> Any:
        state = self._runs.get(task.id)
        context_task = task
        if state is not None and state.speculative_recovery_pending:
            metadata = dict(task.metadata or {})
            metadata["_runtime_recovery_hint"] = self._recovery_hint(state)
            context_task = replace(task, metadata=metadata)
        if state is not None and state.generated_recovery_pending:
            metadata = dict(task.metadata or {})
            metadata["_runtime_recovery_hint"] = self._generated_recovery_hint(state)
            context_task = replace(task, metadata=metadata)
        if state is not None:
            adaptive = project_adaptive_decision(state)
            if adaptive is not None and adaptive.get("kind") != "ordinary_reasoning":
                metadata = dict(context_task.metadata or {})
                metadata["_adaptive_recovery"] = adaptive
                context_task = replace(task, metadata=metadata)
            metadata = dict(context_task.metadata or {})
            metadata["_capability_needs"] = tuple(state.capability_needs)
            metadata["_discovery_gaps"] = tuple(state.discovery_gaps)
            if state.work_graph is not None:
                metadata["_task_work_graph"] = state.work_graph.to_record()
            context_task = replace(task, metadata=metadata)
        return context_task

    async def _load_recent(self, task: Any) -> list[Message]:
        if not task.session_id:
            return []
        try:
            loader = getattr(self._messages, "list_causal_messages", None)
            if loader is not None:
                return await loader(task.session_id, task.id)
            loader = getattr(self._messages, "list_task_messages", None)
            if loader is not None:
                return await loader(task.session_id, task.id)
            loader = getattr(self._messages, "list_recent_session_messages", None)
            if loader is None:
                loader = self._messages.list_session_messages
            return await loader(task.session_id)
        except Exception as exc:
            raise ContextIntegrityError(
                f"canonical transcript unavailable for session {task.session_id}",
                cause=exc,
                session_id=task.session_id,
            ) from exc

    async def _emit_context_evidence(self, task: Any, compiled: Any) -> None:
        strategy = compiled.strategy
        await self._emit(
            "StrategySelected",
            {
                **strategy.to_dict(),
                "selection_record": (
                    compiled.strategy_selection_record.to_record()
                    if compiled.strategy_selection_record is not None
                    else None
                ),
            },
            task,
        )
        if compiled.degradations:
            await self._emit(
                "DiagnosticsProduced",
                {
                    "kind": "context_degradation",
                    "degradations": [
                        {"source": d.source, "scope": d.scope, "detail": d.detail}
                        for d in compiled.degradations
                    ],
                    "count": len(compiled.degradations),
                },
                task,
            )
        if compiled.selected_skill_versions or compiled.skill_selection_records:
            await self._emit(
                "SkillContextSelected",
                {
                    "skills": [
                        {"skill_id": skill_id, "version": version}
                        for skill_id, version in compiled.selected_skill_versions
                    ],
                    "selection_records": [
                        record.to_record()
                        for record in compiled.skill_selection_records
                        if hasattr(record, "to_record")
                    ],
                    "source": "context_injection",
                },
                task,
            )
        if strategy.missing_affordance:
            await self._emit(
                "AffordanceGapDetected",
                {
                    "missing_affordance": strategy.missing_affordance,
                    "route": strategy.route,
                },
                task,
            )
        if strategy.capability_needs or strategy.discovery_gaps or strategy.activation_decisions:
            await self._emit(
                "CapabilityDecision",
                {
                    "decision": strategy.decision,
                    "route": strategy.route,
                    "needs": [item.to_record() for item in strategy.capability_needs],
                    "gaps": [item.to_record() for item in strategy.discovery_gaps],
                    "decisions": [
                        item.to_record() for item in strategy.activation_decisions
                    ],
                    "opportunities": [
                        item.to_record() for item in strategy.capability_opportunities
                    ],
                },
                task,
            )
