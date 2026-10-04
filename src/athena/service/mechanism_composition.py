"""Binding the composition root's subordinate mechanism owners.

Split out of :meth:`~athena.service.service.AthenaService.__init__` at a real
ownership boundary: the service owns *which* collaborators exist and what they
may reach; this module owns the act of constructing and binding them.

The property that matters is that every collaborator is reached through a
**late-bound accessor**, not a captured value --
``task_manager=lambda: self._task_manager`` rather than
``task_manager=self._task_manager``. Most owners are constructed *before* the
store they need, because startup opens the database and creates the task
manager later. A captured value would bind ``None`` forever; a lambda re-reads
at call time and always sees the live owner.

Constructing these once at init is deliberate. Facades are stable mechanism
objects; rebuilding one per API call obscures ownership and recreates the same
service binding on every request.

The composition root remains the only place that decides what exists. This
module builds owners that delegate back through it -- it grants no authority.
"""

from __future__ import annotations

from typing import Any

from athena.service.self_host import SelfHostService
from athena.service.candidates import CandidateService
from athena.service.provider_runtime import ProviderRuntime
from athena.service.reasoning_support import ReasoningSupport
from athena.service.capability_profile_support import CapabilityProfileSupport
from athena.service.mcp_runtime import MCPRuntime
from athena.service.task_api import TaskAPI
from athena.service.task_inspection import TaskInspectionService
from athena.service.task_observation import TaskObservationService
from athena.service.user_turn_support import UserTurnSupport
from athena.service.steering import TaskSteeringService
from athena.service.resource_cleanup_support import ResourceCleanupSupport
from athena.service.verification_support import VerificationSupport
from athena.service.mutation_support import MutationSupport
from athena.service.affordance_support import AffordanceSupport
from athena.service.task_intake import TaskIntake
from athena.service.direct_execution import DirectExecutionService
from athena.service.direct_execution import DirectExecutionPorts
from athena.service.interaction import OperatorInteractionService
from athena.service.operator_query import OperatorQueryService
from athena.service.recovery import RecoveryCoordinator
from athena.service.pack_api import PackAPI

__all__ = ["bind_mechanisms"]


def bind_mechanisms(service: Any) -> None:
    """Construct and bind every subordinate mechanism owner onto ``service``."""
    s = service
    s._self_host = SelfHostService(s)
    s._candidates = CandidateService(s)
    s._provider_runtime = ProviderRuntime(s)
    s._reasoning_support = ReasoningSupport(usage_store=lambda: s._provider_usage_store)
    s._capability_profile_support = CapabilityProfileSupport(
                config=s.config,
                registry=lambda: s._registry,
                mcp_status=s.mcp_status,
                skill_get=s._skill_get_for_profile,
                pack_inspect=s._pack_inspect_for_profile,
                delegate_preflight=lambda name: s._delegate_registry.preflight(name),
            )
    s._mcp_runtime = MCPRuntime(s)
    s._task_api = TaskAPI(s)
    s._task_inspection = TaskInspectionService(
                get_task=s.get_task,
                get_result=s.get_result,
                stream_events=s.stream_events,
            )
    s._task_observation = TaskObservationService(
                task_store=lambda: s._store_tasks,
                task_api=s._task_api,
                schedule_store=lambda: s._store_schedules,
                workflow_store=lambda: s._workflow_store,
                default_workspace=s._default_workspace,
                cache_namespace=s.config.cache_namespace,
                sessions=lambda: s._sessions,
                browser=lambda: s._browser,
                event_store=lambda: s._store_events,
            )
    s._user_turn_support = UserTurnSupport(lambda: s._store_messages)
    s._task_steering = TaskSteeringService(
                store=lambda: s._steering_store,
                task_manager=lambda: s._task_manager,
                get_status=s.get_task_status,
                worker=lambda: s._worker,
                principal_id=s.config.cache_namespace,
            )
    s._resource_cleanup = ResourceCleanupSupport(
                finalizer=lambda: s._resource_finalizer,
                task_manager=lambda: s._task_manager,
                pending_store=lambda: s._pending_finalization_store,
                startup_health=s._startup_health,
            )
    s._verification_support = VerificationSupport(
                events=lambda: s._store_events,
                executions=lambda: s._store_executions,
                mutations=lambda: s._store_mutations,
                research=lambda: s._research_store,
                get_result=s.get_result,
                world_state=s.world_state,
            )
    s._mutation_support = MutationSupport(
                project_index=lambda: s._project_index_coordinator,
                world_states=lambda: s._world_states,
                world_state_store=lambda: s._world_state_store,
            )
    s._affordance_support = AffordanceSupport(
                fabric=lambda: s._fabric,
                scratch=s._scratch,
                workflow_store=lambda: s._workflow_store,
            )
    s._task_intake = TaskIntake(s)
    s._direct_execution = DirectExecutionService(ports=DirectExecutionPorts(s))
    s._interaction = OperatorInteractionService(s)
    s._operator_query = OperatorQueryService(s)
    s._recovery = RecoveryCoordinator(s)
    s._pack_api = PackAPI(
                manager=lambda: s._pack_manager,
                workspace_root=lambda: s.config.workspace_root,
            )