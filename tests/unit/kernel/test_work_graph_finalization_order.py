from __future__ import annotations

from types import SimpleNamespace

import pytest

from athena.kernel.kernel import AgentKernel
from athena.kernel.run_finalizer import RunFinalizer
from athena.protocol.tasks import TaskStatus
from athena.protocol.termination import TerminationDecision


@pytest.mark.asyncio
async def test_speculative_proof_precedes_work_graph_verification():
    calls: list[str] = []

    class Coordinator:
        async def prepare_completion(self, task, decision):
            calls.append("reality-proof")
            return SimpleNamespace(decision=decision, committed=False, reconciliation=None)

        async def mark_finalized(self, task_id):
            calls.append("reality-finalized")

        async def discard_incomplete(self, task_id, terminal_status):
            return None

    class Lifecycle:
        async def finalize(self, *args, **kwargs):
            calls.append("lifecycle-finalize")
            return object()

    class Kernel:
        _reality_coordinator = Coordinator()
        _lifecycle = Lifecycle()

        async def _reconcile_work_graph(self, task, state, decision, *, existing=None):
            reconciliation = await RunFinalizer._reconcile_work_graph(
                self, task, state, decision, existing=existing
            )
            calls.append(f"graph-verify:{decision.status.value}")
            return reconciliation

    finalizer = RunFinalizer(Kernel())
    await finalizer._finalize_decision(
        SimpleNamespace(id="task"),
        SimpleNamespace(
            model_escalation=None,
            model_escalation_outcome_emitted=False,
            work_evidence=[],
            work_graph=None,
            input_tokens=0,
            output_tokens=0,
            model_calls=0,
            cost=0,
            cost_known=True,
            elapsed_ms=0,
        ),
        TerminationDecision(True, "proofed", TaskStatus.COMPLETE),
    )
    assert calls.index("reality-proof") < calls.index("graph-verify:COMPLETE")
    assert calls.index("graph-verify:COMPLETE") < calls.index("lifecycle-finalize")


@pytest.mark.asyncio
async def test_completion_does_not_retroactively_verify_pending_milestones(tmp_path):
    """A complete objective does not retroactively close pending milestones.

    This is the regression for the false development-chronology defect: the
    graph must describe real milestone order, not narrate it after COMPLETE.
    """
    from athena.tasks.work_graph import TaskWorkGraph

    graph = TaskWorkGraph("task-chain")
    graph.initialize(objective="repair", acceptance_criteria=())
    graph.add_milestone("first", title="first")
    graph.add_milestone("second", title="second", dependencies=("first",))
    graph.activate("first", evidence=("kernel",))
    updates = []
    events = []

    class Tasks:
        async def update_metadata(self, task_id, values):
            updates.append(values)

    class Kernel:
        _checkpoint_manager = None
        _task_store = Tasks()

        async def _emit(self, type_, payload, task):
            events.append((type_, payload))

        async def _record_work_graph_observation(self, task, state, result):
            return await AgentKernel._record_work_graph_observation(self, task, state, result)

        async def _activate_work_graph_node(self, task, state, node_id, *, evidence=()):
            return await AgentKernel._activate_work_graph_node(
                self, task, state, node_id, evidence=evidence
            )

    await AgentKernel._reconcile_work_graph(
        Kernel(),
        SimpleNamespace(id="task-chain", workspace=SimpleNamespace(root=str(tmp_path))),
        SimpleNamespace(work_graph=graph),
        __import__("athena.protocol.termination", fromlist=["TerminationDecision"]).TerminationDecision(
            terminal=True,
            status=TaskStatus.COMPLETE,
            reason="objective",
        ),
    )
    # The activated milestone was not retroactively closed and the dependent
    # pending milestone was not activated after objective-complete.
    assert graph.nodes["first"].status == "IN_PROGRESS"
    assert graph.nodes["second"].status == "PENDING"
    assert updates == []
    assert events == []


@pytest.mark.asyncio
async def test_completion_chain_stops_when_checkpoint_rejects_milestone(tmp_path):
    from athena.protocol.tasks import TaskStatus
    from athena.tasks.work_graph import TaskWorkGraph

    graph = TaskWorkGraph("task-chain-failure")
    graph.initialize(objective="repair", acceptance_criteria=())
    graph.add_milestone("first", title="first")
    graph.activate("first", evidence=("kernel",))

    class Checkpoints:
        async def capture(self, **kwargs):
            raise OSError("checkpoint unavailable")

    class Tasks:
        async def update_metadata(self, task_id, values):
            return None

    class Kernel:
        _checkpoint_manager = Checkpoints()
        _task_store = Tasks()

        async def _emit(self, type_, payload, task):
            return None

        async def _record_work_graph_observation(self, task, state, result):
            return await AgentKernel._record_work_graph_observation(self, task, state, result)

        async def _activate_work_graph_node(self, task, state, node_id, *, evidence=()):
            return await AgentKernel._activate_work_graph_node(
                self, task, state, node_id, evidence=evidence
            )

    await AgentKernel._reconcile_work_graph(
        Kernel(),
        SimpleNamespace(id="task-chain-failure", workspace=SimpleNamespace(root=str(tmp_path))),
        SimpleNamespace(work_graph=graph),
        __import__("athena.protocol.termination", fromlist=["TerminationDecision"]).TerminationDecision(
            terminal=True,
            status=TaskStatus.COMPLETE,
            reason="objective",
        ),
    )
    assert graph.nodes["first"].status == "IN_PROGRESS"
