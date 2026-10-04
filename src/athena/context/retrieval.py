"""Context retrieval mechanism (P1-10).

Extracted from ContextCompiler. Mechanism, not a second authority: every
store (transcript, memory, skills, research, context blocks, capability
registry, workspace reader) resolves through the owning compiler instance
(``self._c``), and the degradation ledger stays on the owner so
``athena inspect`` sees one truthful degradation view. The compiler alone
decides WHAT enters the compiled context; this module holds HOW each
bounded source is loaded and scoped.
"""

from __future__ import annotations

import hashlib
import json
import logging
import re
from typing import TYPE_CHECKING, Any, Mapping, Sequence

from athena.context.provenance import prov
from athena.context.block_entries import context_block_entries
from athena.context.research_entries import research_entries
from athena.context.scoring import (
    MEMORY_SCOPE_WEIGHTS as _MEMORY_SCOPE_WEIGHTS,
    strong_matches as _strong_matches,
)
from athena.context.selection import estimate_tokens
from athena.protocol.capabilities import CapabilityDescriptor
from athena.protocol.errors import (
    CapabilityReadinessError,
    ContextAuthorityUnavailable,
    ContextIntegrityError,
)
from athena.context.memory_scopes import (
    COMBINED_LIMIT as _COMBINED_LIMIT,
    MEMORY_CACHE_MAX as _MEMORY_CACHE_MAX,
    memory_scopes as _memory_scopes,
    search_each_scope as _search_each_scope,
    lexical_scopes as _lexical_scopes,
)
from athena.context.disclosure import (
    ensure_reflection_visible,
    load_capability_surface,
    fallback_bundle,
    select_relevant_capabilities,
)
from athena.protocol.messages import Message, Role, SourceType, TrustClass
from athena.protocol.tasks import TaskSpec
from athena.context.task_tags import normalized_task_tags
from athena.skills.selector import SkillSelector
from athena.strategy import StrategyAffordance

from athena.context.contracts import (
    ContextEntry as _Entry,
    ContextStaticContext as _StaticContext,
    SkillRetrieval,
    MemoryCacheKey as _MemoryCacheKey,
    MemoryRetrievalMode,
)

if TYPE_CHECKING:
    from athena.context.compiler import ContextCompiler

__all__ = ["ContextRetrieval"]

_logger = logging.getLogger("athena.context")


def _agents_entry(path, text):
    from athena.context.compiler import _agents_entry as fn

    return fn(path, text)


def _message_entry(msg, *, is_last=False):
    from athena.context.compiler import _message_entry as fn

    return fn(msg, is_last=is_last)


def _memory_entry(rec):
    from athena.context.compiler import _memory_entry as fn

    return fn(rec)


def _skill_entry(skill):
    from athena.context.compiler import _skill_entry as fn

    return fn(skill)


def _workflow_entry(workflow):
    from athena.context.compiler import _workflow_entry as fn

    return fn(workflow)


class ContextRetrieval:
    """Bounded source retrieval owned by ContextCompiler."""

    def __init__(self, compiler: "ContextCompiler") -> None:
        self._c = compiler

    async def _load_research(self, task: TaskSpec) -> list[_Entry]:
        """Project bounded research snippets for this turn.

        Research snapshots are external content, never instructions.
        """
        return await research_entries(
            self._c._research_store,
            task,
            on_degradation=self._c._record_degradation,
        )

    async def _load_transcript(self, task: TaskSpec) -> list[Message]:
        if task.session_id and self._c._message_store is not None:
            try:
                m = self._c._message_store
                if getattr(task, "id", None) and hasattr(m, "list_causal_messages"):
                    return list(await m.list_causal_messages(task.session_id, task.id))
                if getattr(task, "id", None) and hasattr(m, "list_task_messages"):
                    return list(await m.list_task_messages(task.session_id, task.id))
                if hasattr(m, "list_recent_session_messages"):
                    return list(await m.list_recent_session_messages(task.session_id))
                if hasattr(m, "list_session_messages"):
                    return list(await m.list_session_messages(task.session_id))
                if hasattr(m, "list_recent_messages"):
                    return list(await m.list_recent_messages(task.session_id))
                if hasattr(m, "list_messages"):
                    return list(await m.list_messages(task.session_id))
            except Exception as exc:
                raise ContextIntegrityError(
                    f"canonical transcript unavailable for session {task.session_id}",
                    cause=exc,
                    session_id=task.session_id,
                ) from exc
        return []

    async def _load_workflows(self, task: TaskSpec) -> list[_Entry]:
        """Discover promoted workflows relevant to an ordinary task."""
        store = self._c._workflow_store
        if store is None or not task.objective.strip():
            return []
        try:
            workflows = await store.list(
                task_id=task.id,
                project_id=task.workspace.id if task.workspace else None,
                user_id=self._c._principal_id,
            )
        except Exception as exc:
            self._c._record_degradation("workflows", exc)
            return []
        terms = {
            token
            for token in re.findall(r"[a-zA-Z0-9][a-zA-Z0-9_-]{1,}", task.objective.lower())
            if len(token) > 2
        }
        entries: list[_Entry] = []
        for workflow in workflows or ():
            if not getattr(workflow, "enabled", True):
                continue
            if getattr(workflow, "lifecycle_state", "ACTIVE") not in {"ACTIVE", "PROMOTED"}:
                continue
            haystack = " ".join(
                (getattr(workflow, "name", ""), getattr(workflow, "description", ""))
            ).lower()
            if terms and not any(token in haystack for token in terms):
                continue
            entries.append(_workflow_entry(workflow))
            if len(entries) >= 4:
                break
        return entries

    async def _load_memories(
        self, task: TaskSpec, *, mode: "MemoryRetrievalMode" | None = None
    ) -> list[Any]:
        """Retrieve memory for one turn across the eligible scopes."""
        if mode is None:
            mode = MemoryRetrievalMode.WORK
        store = self._c._memory_store
        if store is None:
            return []
        algorithm = str(
            getattr(self._c, "_memory_retrieval_algorithm", "relevance") or "relevance"
        ).casefold()
        cache_key = self._memory_cache_key(task, mode, store, algorithm)
        if cache_key is not None:
            cached = self._c._memory_cache.get(cache_key)
            if cached is not None:
                self._c._memory_cache.move_to_end(cache_key)
                return list(cached)

        result = await self._retrieve_memories(task, store, algorithm=algorithm, mode=mode)
        if result is None:
            # Combined retrieval failed.  Only an explicitly configured
            # fallback may continue, and only lexically.
            if self._c._memory_retrieval_fallback == "relevance":
                return await self._load_memories_lexically(task, mode=mode)
            return []
        if mode is MemoryRetrievalMode.WORK:
            result = _strong_matches(task.objective, result)
        self._memory_cache_store(cache_key, result)
        return result

    def _memory_cache_key(
        self,
        task: TaskSpec,
        mode: "MemoryRetrievalMode",
        store: Any,
        algorithm: str,
    ) -> "_MemoryCacheKey | None":
        """Build the cache key, including the embedding generation.

        A semantic or hybrid store must invalidate when the embedding model
        changes, otherwise a stale semantic result outlives its index.
        """
        generation = getattr(store, "generation", None)
        if not isinstance(generation, int):
            return None
        embedding_generation = ""
        if algorithm in {"semantic", "hybrid"}:
            provider = getattr(store, "embedding_provider", None)
            embedding_generation = ":".join(
                (
                    str(
                        getattr(provider, "model", type(provider).__name__) if provider else "none"
                    ),
                    str(getattr(provider, "version", "1") if provider else "1"),
                )
            )
        return _MemoryCacheKey(
            task.id,
            mode.value,
            generation,
            retrieval_algorithm=algorithm,
            embedding_generation=embedding_generation,
        )

    def _memory_cache_store(self, cache_key: "_MemoryCacheKey | None", records: list[Any]) -> None:
        """Cache one retrieval result, evicting oldest-first past the bound."""
        if cache_key is None:
            return
        self._c._memory_cache[cache_key] = tuple(records)
        self._c._memory_cache.move_to_end(cache_key)
        while len(self._c._memory_cache) > _MEMORY_CACHE_MAX:
            self._c._memory_cache.popitem(last=False)

    async def _retrieve_memories(
        self, task: TaskSpec, store: Any, *, algorithm: str, mode: "MemoryRetrievalMode"
    ) -> list[Any] | None:
        """Combined weighted retrieval, or None when the store has no such path.

        Returning ``None`` (rather than an empty list) is deliberate: an empty
        list is a real answer, while ``None`` means combined retrieval was
        unavailable and the configured fallback policy applies.
        """
        combined = getattr(store, "search_scopes", None)
        if not callable(combined):
            return await self._search_memories_per_scope(task, store)
        scopes = _memory_scopes(task, principal_id=self._c._principal_id)
        try:
            retrieve_scopes = getattr(store, "retrieve_scopes_weighted", None)
            if callable(retrieve_scopes):
                return list(
                    await retrieve_scopes(
                        task.objective,
                        scopes,
                        limit=_COMBINED_LIMIT,
                        mode=algorithm,
                        weights=_MEMORY_SCOPE_WEIGHTS,
                    )
                )
            return list(await combined(task.objective, scopes, limit=_COMBINED_LIMIT))
        except Exception as exc:
            self._c._record_degradation("memory", exc, scope="scopes")
            return None

    async def _search_memories_per_scope(self, task: TaskSpec, store: Any) -> list[Any]:
        """Per-scope search for stores without a combined retrieval path."""
        scopes = _memory_scopes(task, principal_id=self._c._principal_id)
        return await _search_each_scope(
            store,
            task,
            scopes,
            on_error=lambda exc, scope: self._c._record_degradation(
                "memory", exc, scope=scope.value
            ),
        )

    async def _load_memories_lexically(
        self, task: TaskSpec, *, mode: "MemoryRetrievalMode"
    ) -> list[Any]:
        """Explicit configured fallback for unavailable combined retrieval."""
        store = self._c._memory_store
        if store is None:
            return []
        out = await _search_each_scope(
            store,
            task,
            _lexical_scopes(task, principal_id=self._c._principal_id),
            on_error=lambda exc, scope: self._c._record_degradation(
                "memory", exc, scope=scope.value
            ),
        )
        if mode is MemoryRetrievalMode.WORK:
            out = _strong_matches(task.objective, out)
        return out

    async def _load_skills(self, task: TaskSpec, *, inventory=None) -> SkillRetrieval:
        if self._c._skill_loader is None:
            return SkillRetrieval()
        try:
            available = list(await self._c._skill_loader.load_active())
        except Exception as exc:
            self._c._record_degradation("skills", exc)
            return SkillRetrieval()
        if not available:
            return SkillRetrieval()
        plan = getattr(task, "execution_plan", None)
        mutation_mode = getattr(plan, "isolation_floor", None) if plan else None
        records, selected = await SkillSelector(min_score=0.01).select_with_evidence(
            task_objective=task.objective,
            available=available,
            limit=self._c.skill_limit,
            task_context={
                "objective": task.objective,
                "project_id": task.workspace.id if task.workspace else None,
                "principal_id": self._c._principal_id,
                "available_capabilities": tuple(getattr(inventory, "available_capabilities", ())),
                "effective_inventory": inventory,
                "environment": getattr(task.workspace, "execution_backend", None)
                if task.workspace
                else None,
                "dependencies": (task.metadata or {}).get("dependencies", ()),
                "resource_classes": tuple(
                    str(item) for item in getattr(inventory, "resource_classes", ()) or ()
                ),
                "policy_revision": getattr(inventory, "policy_revision", "")
                if inventory is not None
                else "",
                "tags": normalized_task_tags(task),
                "task_properties": {
                    "work_class": str(
                        getattr(getattr(plan, "work_class", None), "value", "") or ""
                    ),
                    "speculation_depth": str(
                        getattr(getattr(plan, "speculation_depth", None), "value", "") or ""
                    ),
                    "mutation_mode": str(getattr(mutation_mode, "value", mutation_mode) or ""),
                },
                "incompatible_intents": (),
            },
        )
        return SkillRetrieval(skills=tuple(selected), records=tuple(records))

    async def _load_context_blocks(self, task: TaskSpec) -> list[_Entry]:
        return await context_block_entries(
            self._c._context_block_store,
            task,
            principal_id=self._c._principal_id,
            on_degradation=self._c._record_degradation,
        )

    async def _load_capabilities(
        self,
        *,
        task: TaskSpec | None = None,
        require_tools: bool = False,
        inventory=None,
    ) -> tuple[tuple[CapabilityDescriptor, ...], tuple[StrategyAffordance, ...], str]:
        from athena.context.compiler import _strategy_affordance  # noqa: PLC0415

        reg = self._c._capability_registry
        if inventory is not None:
            descriptors = [
                item.descriptor
                for item in inventory.capabilities
                if item.policy_reason == "permitted"
            ]
            descriptors, records, discovery_state = await self._select_relevant_capabilities(
                reg,
                descriptors,
                task,
            )
            descriptors = self._promote_exactly_required(
                descriptors,
                inventory,
                task,
            )
            if descriptors:
                return (
                    tuple(descriptors),
                    tuple(
                        _strategy_affordance(
                            descriptor,
                            {
                                **dict(records.get(descriptor.id) or {}),
                                "dependency_ready": (
                                    inventory.capability(descriptor.id).dependency_ready
                                ),
                                "environment_compatible": (
                                    inventory.capability(descriptor.id).environment_compatible
                                ),
                            },
                        )
                        for descriptor in descriptors
                    ),
                    discovery_state,
                )
            if require_tools:
                raise CapabilityReadinessError(
                    "tool-required task has no policy-permitted capability surface"
                )
            return (), (), discovery_state
        return await load_capability_surface(
            registry=reg,
            descriptors=None,
            task=task,
            principal_id=self._c._principal_id,
            capability_limit=self._c.capability_limit,
            on_degradation=self._c._record_degradation,
            require_tools=require_tools,
            to_affordance=_strategy_affordance,
        )

    @staticmethod
    def _promote_exactly_required(
        descriptors: list[CapabilityDescriptor],
        inventory: Any,
        task: TaskSpec | None,
    ) -> list[CapabilityDescriptor]:
        """Add a capability that observed execution evidence required by exact id.

        Discovery ranks; it does not get to hide a primitive the run has
        already established it needs.
        """
        gaps = (task.metadata or {}).get("_discovery_gaps", ()) if task else ()
        needs = (task.metadata or {}).get("_capability_needs", ()) if task else ()
        exact_ids = {
            str(item.get("required_capability") or "")
            for item in (*needs, *gaps)
            if isinstance(item, Mapping) and item.get("required_capability")
        }
        promoted = list(descriptors)
        for exact_id in exact_ids:
            entry = next((item for item in inventory.capabilities if item.id == exact_id), None)
            if (
                entry is not None
                and entry.policy_reason == "permitted"
                and entry.available
                and all(item.id != exact_id for item in promoted)
            ):
                promoted.append(entry.descriptor)
        return promoted

    async def _select_relevant_capabilities(
        self,
        registry: Any,
        descriptors: list[CapabilityDescriptor],
        task: TaskSpec | None,
    ) -> tuple[list[CapabilityDescriptor], dict[str, dict[str, Any]], str]:
        """Delegate progressive disclosure to its owner."""
        return await select_relevant_capabilities(
            search=getattr(registry, "search", None),
            descriptors=descriptors,
            task=task,
            principal_id=self._c._principal_id,
            capability_limit=self._c.capability_limit,
            on_degradation=self._c._record_degradation,
        )

    def _ensure_reflection_visible(
        self,
        selected: list[CapabilityDescriptor],
        descriptors: list[CapabilityDescriptor],
    ) -> list[CapabilityDescriptor]:
        return ensure_reflection_visible(selected, descriptors)

    def _fallback_bundle(
        self,
        descriptors: list[CapabilityDescriptor],
        task: TaskSpec,
    ) -> list[CapabilityDescriptor]:
        return fallback_bundle(descriptors, task)

    async def _collect_entries(
        self,
        task: TaskSpec,
        recent: Sequence[Any] | None,
        static: "_StaticContext",
    ) -> list[_Entry]:
        out: list[_Entry] = []
        graph = (task.metadata or {}).get("_task_work_graph")
        if isinstance(graph, Mapping) and graph.get("nodes"):
            nodes = list(graph.get("nodes") or ())
            ready = [
                str(node.get("node_id"))
                for node in nodes
                if str(node.get("status") or "PENDING") == "PENDING"
            ]
            verified = [
                str(node.get("node_id")) for node in nodes if str(node.get("status")) == "VERIFIED"
            ]
            text = (
                "[durable task work graph; kernel retains action authority]\n"
                f"revision: {graph.get('revision')} ready={ready} verified={verified}\n"
                + json.dumps(nodes, sort_keys=True, separators=(",", ":"))[:6000]
            )
            out.append(
                _Entry(
                    name="task:work-graph",
                    text=text,
                    tokens=estimate_tokens(text),
                    role=Role.USER,
                    category="task_state",
                    trust=TrustClass.CONFIGURED_INSTRUCTION,
                    mandatory=True,
                    provenance=prov(
                        SourceType.TASK,
                        source_id=task.id,
                        trust=TrustClass.CONFIGURED_INSTRUCTION,
                        scope="work_graph",
                    ),
                )
            )
        out.extend(await self._load_context_digests(task))
        transcript = list(recent) if recent else await self._c._load_transcript(task)
        # ``!!`` direct escapes are durable audit records, but explicitly opt
        # out of the next model context. Keeping this at the compiler boundary
        # preserves one transcript while honoring the OI-style display-only
        # escape semantics.
        transcript = [
            m
            for m in transcript
            if not (
                getattr(m, "metadata", None)
                and m.metadata.get("direct_execution")
                and m.metadata.get("inject_into_context") is False
            )
        ]
        for i, m in enumerate(transcript):
            out.append(_message_entry(m, is_last=(i == len(transcript) - 1)))
        for rec in static.memories:
            out.append(_memory_entry(rec))
        for s in static.skills:
            out.append(_skill_entry(s))
        for workflow in static.workflows:
            out.append(_workflow_entry(workflow))
        out.extend(static.research)
        return out

    async def _load_context_digests(self, task: TaskSpec) -> list[_Entry]:
        store = self._c._context_digest_store
        if store is None or not task.session_id:
            return []
        try:
            digest = await store.latest_for_session(task.session_id, self._c._principal_id)
        except Exception as exc:
            self._c._record_degradation("context_digest", exc, scope=task.session_id)
            return []
        entries: list[_Entry] = []
        if digest is None:
            return entries
        fields = digest.normalized_fields()
        rendered = "\n".join(
            f"{name}: {json.dumps(value, sort_keys=True, default=str)}"
            for name, value in fields.items()
            if value
        )
        if not rendered:
            return entries
        text = (
            f"[durable context digest level {digest.level}; "
            f"task={digest.task_id}; anchors={','.join(digest.transcript_anchors[:8])}]\n"
            f"{rendered}\nRecovery queries: " + ", ".join(digest.recovery_queries[:8])
        )[:8_000]
        entries.append(
            _Entry(
                name=f"digest:{digest.id}",
                text=text,
                tokens=estimate_tokens(text),
                role=Role.USER,
                category="task_state",
                trust=TrustClass.AGENT_CURATED,
                mandatory=True,
                provenance=prov(
                    SourceType.RUNTIME,
                    source_id=digest.id,
                    trust=TrustClass.AGENT_CURATED,
                    scope="context_digest",
                ),
                cache_zone="dynamic",
            )
        )
        return entries

    def _project_entries(self, workspace: str | None) -> list[_Entry]:
        reader = self._c._workspace_reader
        if reader is None or not hasattr(reader, "list_agents_md"):
            return []
        snapshot = getattr(reader, "snapshot", None)
        files: list[tuple[str, str]]
        revision: str
        try:
            if callable(snapshot):
                raw_revision, raw_files = snapshot()
                revision = str(raw_revision)
                files = list(raw_files or ())
            else:
                files = list(reader.list_agents_md())
                revision = hashlib.sha256(
                    json.dumps(files, sort_keys=True, default=str).encode("utf-8")
                ).hexdigest()
        except Exception as exc:
            # Configured project instructions are authority-bearing, not
            # optional enrichment. Failure to inspect the hierarchy must fail
            # closed rather than let the model continue without its contract.
            raise ContextAuthorityUnavailable(
                f"workspace instruction authority unavailable: {exc}", cause=exc
            ) from exc
        key = str(workspace or "")
        cached = self._c._project_cache.get(key)
        if cached is not None and cached[0] == revision:
            return list(cached[1])
        entries = tuple(_agents_entry(path, text) for path, text in files)
        self._c._project_cache[key] = (revision, entries)
        return list(entries)
