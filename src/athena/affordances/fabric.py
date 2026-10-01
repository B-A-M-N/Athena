"""Task/project overlays and reflection over the capability surface."""

from __future__ import annotations

import logging
from typing import Any

from athena.affordances.models import GeneratedCapability
from athena.affordances import fabric_denied, generated_proof
from athena.affordances.discovery import AUTOMATIC_DISCLOSURE
from athena.affordances.optimizer import AffordanceOptimizer
from athena.affordances.overlay_lifecycle import GeneratedOverlayLifecycle
from athena.affordances.persistence import DurableActivationScheduler
from athena.affordances.reflection_ports import FabricReflectionPorts
from athena.affordances.records import GeneratedRecordStore, UNUSABLE_LIFECYCLE_STATES
from athena.affordances.search import CapabilitySearch
from athena.affordances.store import GeneratedCapabilityStore
from athena.protocol.capabilities import (
    Availability,
    CapabilityDescriptor,
    CapabilityInventory,
)
from athena.protocol.capability_inventory import (
    EffectiveCapability,
    EffectiveCapabilityInventory,
)
from athena.protocol.errors import CapabilityUnavailable
from athena.protocol.tasks import WorkspaceSpec
from athena.protocol.tasks import CapabilityPolicy, capability_id_permitted

_logger = logging.getLogger("athena.affordances")



class CapabilityFabric:
    """Effective capability surface: task overlay over project over global.

    Overlay registration validates descriptors immediately but does not put
    them in the global registry.  Task overlays are removed by the service at
    task finalization, preventing generated machinery from leaking across
    principals or tasks.
    """

    def __init__(
        self,
        global_registry: CapabilityInventory,
        *,
        store: GeneratedCapabilityStore | None = None,
    ) -> None:
        self.global_registry = global_registry
        self._store = store
        self._task: dict[str, dict[str, Any]] = {}
        self._project: dict[str, dict[str, Any]] = {}
        self._user: dict[str, dict[str, Any]] = {}
        self._records: dict[str, GeneratedCapability] = {}
        self._history: dict[str, list[dict[str, Any]]] = {}
        self._scheduler = DurableActivationScheduler(self)
        self._lifecycle = GeneratedOverlayLifecycle(
            task=self._task,
            project=self._project,
            user=self._user,
            records=self._records,
            history=self._history,
            store=self._store,
            scheduler=self._scheduler,
            invalidate=self._invalidate_availability,
        )
        self._record_store = GeneratedRecordStore(self)
        self._optimizer = AffordanceOptimizer()
        self._reflection = FabricReflectionPorts(self)
        self._search = CapabilitySearch(
            records=lambda: self._records,
            list_descriptors=self.list_descriptors,
            prerequisite_status=self.prerequisite_status,
            optimizer=self._optimizer,
        )
        self._availability_cache: dict[tuple[Any, ...], tuple[bool, bool]] = {}
        self._generation = 0

    @property
    def generation(self) -> int:
        """Monotonic revision of effective overlays and generated evidence."""
        return self._generation

    def _invalidate_availability(self) -> None:
        self._availability_cache.clear()
        self._generation += 1

    def register_task(self, task_id: str, executor: Any, *, generated=None) -> None:
        self._lifecycle.register_task(task_id, executor, generated=generated)

    def register_project(self, project_id: str, executor: Any, *, generated=None) -> None:
        self._lifecycle.register_project(project_id, executor, generated=generated)

    def register_user(self, user_id: str, executor: Any, *, generated=None) -> None:
        self._lifecycle.register_user(user_id, executor, generated=generated)

    async def activate_generated_revision(
        self,
        generated: GeneratedCapability,
        executor: Any,
        *,
        owner: str,
    ) -> None:
        return await self._lifecycle.activate_generated_revision(generated, executor, owner=owner)

    async def activate_revalidated(
        self,
        generated: GeneratedCapability,
        executor: Any,
        *,
        owner: str,
    ) -> None:
        return await self._lifecycle.activate_revalidated(generated, executor, owner=owner)

    async def activate_canary(self, generated: GeneratedCapability, executor, *, owner: str):
        return await self._lifecycle.activate_canary(generated, executor, owner=owner)

    async def revert_canary(self, capability_id: str, executor, *, owner: str):
        return await self._lifecycle.revert_canary(capability_id, executor, owner=owner)

    async def persist_and_activate(
        self, generated: GeneratedCapability, executor: Any, *, owner: str
    ) -> None:
        return await self._lifecycle.persist_and_activate(generated, executor, owner=owner)

    async def flush(self) -> None:
        """Wait for scheduled overlay persistence before shutdown."""
        await self._scheduler.flush()

    async def update_generated_proof(
        self,
        capability_id: str,
        proof_record: dict[str, Any],
    ) -> None:
        return await generated_proof.update_generated_proof(self, capability_id, proof_record)

    async def persist_generated_candidate(
        self,
        generated: GeneratedCapability,
    ) -> None:
        return await generated_proof.persist_generated_candidate(self, generated)

    def install_persisted_executor(self, generated, executor, *, user_id=None) -> None:
        """Install one already-validated persisted executor at its scope."""
        self._lifecycle.install_persisted_executor(generated, executor, user_id=user_id)

    async def load_persisted(
        self,
        executor_factory,
        *,
        project_id: str | None = None,
        user_id: str | None = None,
        record_validator=None,
    ) -> list[str]:
        return await self._record_store.load_persisted(
            executor_factory,
            project_id=project_id,
            user_id=user_id,
            record_validator=record_validator,
        )

    async def persisted_for(
        self,
        capability_id: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
    ) -> GeneratedCapability | None:
        return await self._record_store.persisted_for(
            capability_id,
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
        )

    async def candidates_for(self, task_id: str) -> list[GeneratedCapability]:
        return await self._record_store.candidates_for(task_id)

    def unregister_task(self, task_id: str) -> None:
        self._lifecycle.unregister_task(task_id)

    def unregister_task_capability(self, task_id: str, capability_id: str) -> None:
        """Detach one task capability after an explicit promotion."""
        self._lifecycle.unregister_task_capability(task_id, capability_id)

    async def deprecate(
        self,
        capability_id: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
        scope: str | None = None,
    ) -> bool:
        """Retire one generated overlay while keeping its provenance record."""
        return await self._lifecycle.deprecate(
            capability_id,
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
            scope=scope,
        )

    def executor_for(
        self,
        capability_id: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
    ) -> Any:
        if task_id and capability_id in self._task.get(task_id, {}):
            executor = self._task[task_id][capability_id]
        elif project_id and capability_id in self._project.get(project_id, {}):
            executor = self._project[project_id][capability_id]
        elif user_id and capability_id in self._user.get(user_id, {}):
            executor = self._user[user_id][capability_id]
        else:
            executor = self.global_registry.executor_for(capability_id)
        record = self._records.get(capability_id)
        if record is not None and record.lifecycle_state in UNUSABLE_LIFECYCLE_STATES:
            raise CapabilityUnavailable(
                f"capability '{capability_id}' requires revalidation "
                f"({record.lifecycle_state.lower()})"
            )
        if executor.descriptor.availability is not Availability.AVAILABLE:
            raise CapabilityUnavailable(
                f"capability '{capability_id}' is {executor.descriptor.availability.value}"
            )
        return executor

    def list_descriptors(
        self,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
    ) -> list[CapabilityDescriptor]:
        return self._reflection.list_descriptors(
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
        )

    def has(
        self,
        capability_id: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
    ) -> bool:
        return self._reflection.has(
            capability_id,
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
        )

    def effective_inventory(
        self,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
        workspace: WorkspaceSpec | None = None,
        policy: CapabilityPolicy | None = None,
        policy_revision: str = "task",
    ) -> EffectiveCapabilityInventory:
        """Project one current fabric state for disclosure and skill selection."""
        entries: list[EffectiveCapability] = []
        environment = ""
        if workspace is not None:
            from athena.execution.environment import ProjectEnvironmentFingerprint

            environment = ProjectEnvironmentFingerprint().fingerprint(workspace)
        for descriptor in self.list_descriptors(
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
        ):
            permitted = capability_id_permitted(descriptor.id, policy)
            dependency_ready, environment_compatible = self.prerequisite_status(
                descriptor.id,
                task_id=task_id,
                project_id=project_id,
                user_id=user_id,
                workspace=workspace,
            )
            entries.append(
                EffectiveCapability(
                    descriptor=descriptor,
                    dependency_ready=dependency_ready if permitted else False,
                    environment_compatible=environment_compatible if permitted else False,
                    policy_reason="permitted" if permitted else "policy_denied",
                )
            )
        # Preserve explicit denials for skill diagnostics without advertising
        # denied descriptors to the model-facing surface.
        denied = tuple(
            str(capability)
            for capability in (policy.deny if policy is not None else ())
            if capability != "*"
        )
        existing = {item.id for item in entries}
        registry = self.global_registry
        entries.extend(
            fabric_denied.denied_descriptors(
                denied,
                existing,
                registry=registry,
                list_descriptors=self._reflection.list_descriptors,
                task_id=task_id,
                project_id=project_id,
                user_id=user_id,
            )
        )
        return EffectiveCapabilityInventory(
            fabric_generation=self.generation,
            registry_generation=getattr(registry, "generation", 0),
            policy_revision=str(policy_revision),
            environment_fingerprint=environment,
            capabilities=tuple(sorted(entries, key=lambda item: item.id)),
        )

    def prerequisite_status(
        self,
        capability_id: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
        workspace: WorkspaceSpec | None = None,
    ) -> tuple[bool, bool]:
        """Return current dependency and environment readiness for discovery.

        This is advisory only. Invocation still resolves the executor and
        applies policy through the dispatcher. Keeping the check here means
        reflection and ranking use the same generated-capability evidence
        instead of each inventing its own availability rules.
        """
        return self._reflection.prerequisite_status(
            capability_id,
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
            workspace=workspace,
        )

    def search(
        self,
        query: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
        limit: int = 12,
        workspace: WorkspaceSpec | None = None,
        mode: str = AUTOMATIC_DISCLOSURE,
    ) -> list[dict[str, Any]]:
        return self._search.search(
            query,
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
            limit=limit,
            workspace=workspace,
            mode=mode,
        )

    def describe(
        self,
        capability_id: str,
        *,
        task_id: str | None = None,
        project_id: str | None = None,
        user_id: str | None = None,
    ) -> dict[str, Any]:
        return self._reflection.describe(
            capability_id,
            task_id=task_id,
            project_id=project_id,
            user_id=user_id,
        )

    def provenance(self, capability_id: str) -> dict[str, Any] | None:
        return self._reflection.provenance(capability_id)

    def history(self, capability_id: str) -> list[dict[str, Any]]:
        return self._reflection.history(capability_id)

    def dependencies(self, capability_id: str) -> list[dict[str, Any]]:
        return self._reflection.dependencies(capability_id)

    def created_this_task(self, task_id: str) -> list[dict[str, Any]]:
        return self._reflection.created_this_task(task_id)


__all__ = ["CapabilityFabric"]
