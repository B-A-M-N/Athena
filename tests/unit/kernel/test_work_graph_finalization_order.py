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
            return SimpleNamespace(decision=decision, committed=False)

        async def mark_finalized(self, task_id):
            calls.append("reality-finalized")

    class Lifecycle:
        async def finalize(self, *args, **kwargs):
            calls.append("lifecycle-finalize")
            return object()

    class Kernel:
        _reality_coordinator = Coordinator()
        _lifecycle = Lifecycle()

        def _emit_model_escalation_outcome(self, task, state, status):
            calls.append("escalation-outcome")

        async def _verify_work_graph_on_complete(self, task, state, status):
            calls.append(f"graph-verify:{status.value}")

    finalizer = RunFinalizer(Kernel())
    await finalizer._finalize_decision(
        SimpleNamespace(id="task"),
        SimpleNamespace(
            model_escalation=None,
            model_escalation_outcome_emitted=False,
            work_evidence=[],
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
async def test_completion_walks_dependent_milestones_with_canonical_proof(tmp_path):
    from athena.protocol.tasks import TaskStatus
    from athena.tasks.work_graph import TaskWorkGraph

    graph = TaskWorkGraph("task-chain")
    graph.initialize(objective="repair", acceptance_criteria=())
    graph.add_milestone("first", title="first")
    graph.add_milestone("second", title="second", dependencies=("first",))
    graph.add_milestone("third", title="third", dependencies=("second",))
    graph.activate("first", evidence=("kernel",))
    updates = []
    events = []

    class Checkpoints:
        def __init__(self):
            self.captured_labels = []
            self.manifests = {}

        async def capture(self, **kwargs):
            self.captured_labels.append(kwargs["label"])
            manifest = {
                "manifest_version": 2,
                "id": f"checkpoint-{len(self.captured_labels)}",
                "task_id": kwargs.get("task_id"),
                "workspace_fingerprint": f"digest-{len(self.captured_labels)}",
                "metadata": {"kind": "verified_work_milestone", "task_id": kwargs.get("task_id")},
            }
            from athena.causal.checkpoint import checkpoint_evidence_digest

            manifest["manifest_digest"] = checkpoint_evidence_digest(manifest)
            self.manifests[manifest["id"]] = manifest
            return manifest

        def _inspect_sync(self, checkpoint_id: str):
            if checkpoint_id not in self.manifests:
                raise KeyError(checkpoint_id)
            return self.manifests[checkpoint_id]

    class Tasks:
        async def update_metadata(self, task_id, values):
            updates.append(values)

    checkpoints = Checkpoints()

    class Kernel:
        _checkpoint_manager = checkpoints
        _task_store = Tasks()

        async def _emit(self, type_, payload, task):
            events.append((type_, payload))

        async def _record_work_graph_observation(self, task, state, result):
            return await AgentKernel._record_work_graph_observation(self, task, state, result)

        async def _activate_work_graph_node(self, task, state, node_id, *, evidence=()):
            return await AgentKernel._activate_work_graph_node(
                self, task, state, node_id, evidence=evidence
            )

    kernel = Kernel()
    state = SimpleNamespace(work_graph=graph)
    await AgentKernel._verify_work_graph_on_complete(
        kernel,
        SimpleNamespace(id="task-chain", workspace=SimpleNamespace(root=str(tmp_path))),
        state,
        TaskStatus.COMPLETE,
    )
    assert [node.status for node in graph.nodes.values() if node.kind == "milestone"] == [
        "VERIFIED",
        "VERIFIED",
        "VERIFIED",
    ]
    assert len(checkpoints.captured_labels) == 3
    assert all(
        any("objective-complete" in evidence for evidence in node.evidence)
        for node in graph.nodes.values()
        if node.kind == "milestone"
    )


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

    await AgentKernel._verify_work_graph_on_complete(
        Kernel(),
        SimpleNamespace(id="task-chain-failure", workspace=SimpleNamespace(root=str(tmp_path))),
        SimpleNamespace(work_graph=graph),
        TaskStatus.COMPLETE,
    )
    assert graph.nodes["first"].status == "IN_PROGRESS"
