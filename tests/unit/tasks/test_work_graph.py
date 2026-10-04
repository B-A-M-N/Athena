import pytest
from types import SimpleNamespace

from athena.protocol.messages import CapabilityResultBlock
from athena.kernel.kernel import AgentKernel

from athena.tasks.work_graph import EvidenceRef, TaskWorkGraph, WorkGraphError


class _AcceptAllResolver:
    def resolve(self, ref):
        return "VERIFIED"


def _graph() -> TaskWorkGraph:
    graph = TaskWorkGraph("task")
    graph.initialize(objective="repair parser", acceptance_criteria=("edge case",))
    graph.add_milestone(
        "baseline",
        title="establish baseline",
        acceptance_criteria=("hidden acceptance test is understood",),
    )
    graph.add_milestone(
        "implementation",
        title="repair dependency",
        dependencies=("baseline",),
        acceptance_criteria=("requested behavior passes",),
    )
    return graph


def test_work_graph_retains_verified_milestone_and_invalidates_dependents():
    graph = _graph()
    graph.activate("baseline", evidence=("kernel-selected",))
    graph.evidence_resolver = _AcceptAllResolver()
    graph.update(
        "baseline",
        status="VERIFIED",
        evidence=("pytest baseline",),
        evidence_refs=(
            EvidenceRef(
                source_kind="verification_receipt",
                source_id="pytest-baseline",
                revision="rev-1",
                digest="digest-1",
            ),
        ),
        checkpoint_id="cp-1",
    )
    assert graph.ready_nodes() == (graph.nodes["implementation"],)
    graph.activate("implementation", evidence=("kernel-selected",))
    graph.evidence_resolver = _AcceptAllResolver()
    graph.update(
        "implementation",
        status="VERIFIED",
        evidence=("acceptance pass",),
        evidence_refs=(
            EvidenceRef(
                source_kind="verification_receipt",
                source_id="acceptance-pass",
                revision="rev-2",
                digest="digest-2",
            ),
        ),
    )
    graph.update("baseline", status="STALE", diagnosis="baseline source changed")
    assert graph.invalidation_set(("baseline",)) == ("implementation",)
    assert graph.nodes["baseline"].checkpoint_id == "cp-1"


def test_work_graph_rejects_cycles_unknown_dependencies_and_verified_early():
    graph = _graph()
    with pytest.raises(WorkGraphError):
        graph.add_milestone("missing", title="bad", dependencies=("unknown",))
    with pytest.raises(WorkGraphError):
        graph.update("implementation", status="VERIFIED")
    record = graph.to_record()
    record["nodes"][0]["dependencies"] = ["implementation"]
    with pytest.raises(WorkGraphError):
        TaskWorkGraph.from_record(record)


def test_work_graph_restart_round_trip_preserves_identity():
    graph = _graph()
    graph.activate("baseline", evidence=("kernel-selected",))
    graph.evidence_resolver = _AcceptAllResolver()
    graph.update(
        "baseline",
        status="VERIFIED",
        evidence=("proof",),
        evidence_refs=(
            EvidenceRef(
                source_kind="verification_receipt",
                source_id="proof",
                revision="rev-1",
                digest="digest-1",
            ),
        ),
        checkpoint_id="cp",
    )
    restored = TaskWorkGraph.from_record(graph.to_record(), evidence_resolver=_AcceptAllResolver())
    assert restored.digest() == graph.digest()
    assert restored.nodes["baseline"].checkpoint_id == "cp"


async def test_kernel_records_typed_milestone_observation_and_persists_graph():
    from athena.tasks.work_graph import TaskWorkGraph

    graph = TaskWorkGraph("task-observation")
    graph.initialize(objective="repair parser", acceptance_criteria=("edge",))
    graph.add_milestone("baseline", title="baseline")
    graph.activate("baseline", evidence=("kernel-selected",))
    updates = []
    events = []

    class _Tasks:
        async def update_metadata(self, task_id, values):
            updates.append((task_id, values))

    async def emit(type_, payload, task):
        events.append((type_, payload))

    class Checkpoints:
        def __init__(self):
            self.manifest = None

        async def capture(self, **kwargs):
            self.manifest = {
                "manifest_version": 2,
                "id": "checkpoint-1",
                "task_id": "task-observation",
                "workspace_fingerprint": "digest-1",
                "metadata": {"kind": "verified_work_milestone", "task_id": "task-observation"},
            }
            from athena.causal.checkpoint import checkpoint_evidence_digest

            self.manifest["manifest_digest"] = checkpoint_evidence_digest(self.manifest)
            return self.manifest

        def _inspect_sync(self, checkpoint_id: str):
            if self.manifest is None or self.manifest.get("id") != checkpoint_id:
                raise KeyError(checkpoint_id)
            return self.manifest

    kernel = SimpleNamespace(_task_store=_Tasks(), _emit=emit, _checkpoint_manager=Checkpoints())
    state = SimpleNamespace(work_graph=graph)
    result = CapabilityResultBlock(
        call_id="call-baseline",
        capability_id="execute",
        ok=True,
        metadata={
            "work_graph": {
                "node_id": "baseline",
                "status": "VERIFIED",
                "evidence": ["service:trusted baseline result"],
            }
        },
    )

    await AgentKernel._record_work_graph_observation(
        kernel,
        SimpleNamespace(id="task-observation", workspace=SimpleNamespace(root="/tmp")),
        state,
        result,
    )

    assert graph.nodes["baseline"].status == "VERIFIED"
    assert updates[0][0] == "task-observation"
    persisted = {node["node_id"]: node for node in updates[0][1]["_task_work_graph"]["nodes"]}
    assert persisted["baseline"]["status"] == "VERIFIED"
    assert events[0][0] == "WorkGraphUpdated"


async def test_kernel_captures_canonical_checkpoint_for_verified_milestone(tmp_path):
    from athena.tasks.work_graph import TaskWorkGraph

    graph = TaskWorkGraph("task-checkpoint")
    graph.initialize(objective="repair", acceptance_criteria=())
    graph.add_milestone("baseline", title="baseline")
    graph.activate("baseline", evidence=("kernel-selected",))
    checkpoint = {
        "manifest_version": 2,
        "id": "canonical-checkpoint-1",
        "task_id": "task-checkpoint",
        "workspace_fingerprint": "digest-1",
        "metadata": {"kind": "verified_work_milestone", "task_id": "task-checkpoint"},
    }
    from athena.causal.checkpoint import checkpoint_evidence_digest

    checkpoint["manifest_digest"] = checkpoint_evidence_digest(checkpoint)
    captured = []

    class Checkpoints:
        async def capture(self, **kwargs):
            captured.append(kwargs)
            return checkpoint

        def _inspect_sync(self, checkpoint_id: str):
            if checkpoint.get("id") != checkpoint_id:
                raise KeyError(checkpoint_id)
            return checkpoint

    class Tasks:
        async def update_metadata(self, task_id, values):
            return None

    async def emit(*args):
        return None

    kernel = SimpleNamespace(_task_store=Tasks(), _emit=emit, _checkpoint_manager=Checkpoints())
    state = SimpleNamespace(work_graph=graph)
    result = CapabilityResultBlock(
        call_id="call-1",
        capability_id="execute",
        ok=True,
        metadata={
            "work_graph": {
                "node_id": "baseline",
                "status": "VERIFIED",
                "evidence": ["service:trusted evidence"],
                # This model-visible field must not become checkpoint authority.
                "checkpoint_id": "model-supplied-fake",
            }
        },
    )
    await AgentKernel._record_work_graph_observation(
        kernel,
        SimpleNamespace(id="task-checkpoint", workspace=SimpleNamespace(root=str(tmp_path))),
        state,
        result,
    )
    assert graph.nodes["baseline"].checkpoint_id == "canonical-checkpoint-1"
    assert captured[0]["label"] == "work-graph:task-checkpoint:baseline"


def test_work_graph_verification_requires_kernel_activation():
    graph = _graph()
    with pytest.raises(WorkGraphError):
        graph.update("baseline", status="VERIFIED", evidence_refs=())
    graph.activate("baseline", evidence=("kernel-selected",))
    graph.evidence_resolver = _AcceptAllResolver()
    graph.update(
        "baseline",
        status="VERIFIED",
        evidence=("service:trusted",),
        evidence_refs=(
            EvidenceRef(
                source_kind="verification_receipt",
                source_id="service:trusted",
                revision="rev-1",
                digest="digest-1",
            ),
        ),
    )
    assert graph.nodes["baseline"].status == "VERIFIED"


async def test_interrupted_complex_task_preserves_verified_milestone_and_revises_diagnosis():
    """Acceptance seam: progress survives interruption without re-investigation."""
    from athena.tasks.work_graph import TaskWorkGraph

    graph = TaskWorkGraph("task-interrupted")
    graph.initialize(objective="repair parser across modules", acceptance_criteria=("requested",))
    graph.add_milestone(
        "architecture",
        title="discover architecture",
        acceptance_criteria=("dependency identified",),
    )
    graph.add_milestone(
        "baseline",
        title="record misleading baseline",
        dependencies=("architecture",),
        acceptance_criteria=("initial failure is understood",),
    )
    graph.add_milestone(
        "implementation",
        title="repair missing dependency",
        dependencies=("baseline",),
        acceptance_criteria=("hidden behavior passes",),
    )
    graph.activate("architecture", evidence=("kernel-selected:architecture",))
    graph.evidence_resolver = _AcceptAllResolver()
    graph.update(
        "architecture",
        status="VERIFIED",
        evidence=("service:dependency:parser-adapter",),
        evidence_refs=(
            EvidenceRef(
                source_kind="verification_receipt",
                source_id="parser-adapter",
                revision="rev-1",
                digest="digest-1",
            ),
        ),
    )
    graph.activate("baseline", evidence=("kernel-selected:baseline",))
    graph.evidence_resolver = _AcceptAllResolver()
    graph.update(
        "baseline",
        status="FAILED",
        evidence=("service:visible-test-failure",),
        diagnosis="initial traceback is misleading; inspect integration adapter",
    )
    failed_digest = graph.digest()
    assert graph.nodes["architecture"].status == "VERIFIED"
    assert "service:dependency:parser-adapter" in graph.nodes["architecture"].evidence
    assert graph.nodes["baseline"].diagnosis != ""

    # Serialize the interrupted state exactly as the task store would.
    restored = TaskWorkGraph.from_record(graph.to_record(), evidence_resolver=_AcceptAllResolver())
    assert restored.digest() == failed_digest
    assert restored.ready_nodes() == ()

    # Resume: preserve architecture, revise the failed diagnosis, then advance.
    restored.update(
        "baseline",
        status="IN_PROGRESS",
        diagnosis="the visible test is stale; adapter contract is the actual baseline",
    )
    restored.evidence_resolver = _AcceptAllResolver()
    restored.update(
        "baseline",
        status="VERIFIED",
        evidence=("service:adapter-contract-reproduced",),
        evidence_refs=(
            EvidenceRef(
                source_kind="verification_receipt",
                source_id="adapter-contract",
                revision="rev-2",
                digest="digest-2",
            ),
        ),
    )
    assert restored.nodes["architecture"].status == "VERIFIED"
    assert restored.nodes["baseline"].evidence[-1] == "service:adapter-contract-reproduced"
    assert restored.ready_nodes() == (restored.nodes["implementation"],)
    assert "initial traceback" not in restored.nodes["baseline"].diagnosis
    assert "adapter contract" in restored.nodes["baseline"].diagnosis


async def test_kernel_records_failed_milestone_diagnosis_and_recovery_requires_change():
    from types import SimpleNamespace
    from athena.kernel.kernel import AgentKernel
    from athena.tasks.work_graph import TaskWorkGraph
    from athena.protocol.messages import CapabilityResultBlock

    graph = TaskWorkGraph("task-failure")
    graph.initialize(objective="repair parser", acceptance_criteria=())
    graph.add_milestone("baseline", title="baseline")
    graph.activate("baseline", evidence=("kernel-selected",))
    updates = []
    events = []

    class _Tasks:
        async def update_metadata(self, task_id, values):
            updates.append(values)

    async def emit(type_, payload, task):
        events.append((type_, payload))

    kernel = SimpleNamespace(_task_store=_Tasks(), _emit=emit, _checkpoint_manager=None)
    state = SimpleNamespace(work_graph=graph)
    failed = CapabilityResultBlock(
        call_id="call-fail",
        capability_id="execute",
        ok=False,
        error="misleading visible test",
        metadata={
            "work_graph": {
                "node_id": "baseline",
                "status": "FAILED",
                "evidence": ["service:visible-test-failure"],
                "diagnosis": "visible failure is misleading; inspect undocumented adapter",
            }
        },
    )
    await AgentKernel._record_work_graph_observation(
        kernel, SimpleNamespace(id="task-failure"), state, failed
    )
    assert graph.nodes["baseline"].status == "FAILED"
    assert "undocumented adapter" in graph.nodes["baseline"].diagnosis
    with pytest.raises(WorkGraphError):
        graph.update(
            "baseline",
            status="IN_PROGRESS",
            diagnosis="visible failure is misleading; inspect undocumented adapter",
        )
    graph.update(
        "baseline",
        status="IN_PROGRESS",
        diagnosis="the adapter contract, not the visible test, is the failing boundary",
    )
    assert graph.nodes["baseline"].status == "IN_PROGRESS"


async def test_successful_capability_records_progress_but_not_verification():
    from types import SimpleNamespace
    from athena.kernel.kernel import AgentKernel
    from athena.protocol.messages import CapabilityResultBlock

    graph = _graph()
    graph.activate("baseline", evidence=("kernel-selected",))
    updates = []
    events = []

    class _Tasks:
        async def update_metadata(self, task_id, values):
            updates.append(values)

    async def emit(type_, payload, task):
        events.append((type_, payload))

    kernel = SimpleNamespace(_task_store=_Tasks(), _emit=emit, _checkpoint_manager=None)
    state = SimpleNamespace(work_graph=graph)
    result = CapabilityResultBlock(
        call_id="call-progress",
        capability_id="execute",
        ok=True,
        output="ran",
    )
    await AgentKernel._record_work_graph_execution_progress(
        kernel, SimpleNamespace(id="task-progress"), state, result
    )
    assert graph.nodes["baseline"].status == "IN_PROGRESS"
    assert any("capability_result" in item for item in graph.nodes["baseline"].evidence)
    assert graph.nodes["baseline"].checkpoint_id is None
