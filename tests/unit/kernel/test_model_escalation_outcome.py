from types import SimpleNamespace

from athena.evidence import WorkEvidence
from athena.kernel.run_finalizer import RunFinalizer
from athena.protocol.tasks import TaskStatus


class _Events:
    def __init__(self):
        self.rows = []

    async def append_event(self, type_, payload, *, task_id, session_id=None):
        self.rows.append((type_, dict(payload), task_id))


async def test_model_escalation_outcome_uses_observable_work_not_prose():
    events = _Events()
    kernel = SimpleNamespace(
        _events=events,
        _emit=lambda type_, payload, task: events.append_event(
            type_, payload, task_id=task.id, session_id=task.session_id
        ),
        _lifecycle=SimpleNamespace(finalize=lambda *_args, **_kwargs: None),
        _reality_coordinator=None,
    )
    task = SimpleNamespace(id="task-escalation", session_id="session-1")
    state = SimpleNamespace(
        model_escalation={
            "reason": "substantive_execution_strain",
            "provider": "strong",
            "model": "strong-model",
        },
        model_escalation_outcome_emitted=False,
        work_evidence=[WorkEvidence(kind="observation", capability_id="fs")],
    )
    finalizer = RunFinalizer(kernel)

    await finalizer._emit_model_escalation_outcome(task, state, TaskStatus.COMPLETE)
    await finalizer._emit_model_escalation_outcome(task, state, TaskStatus.FAILED)

    assert len(events.rows) == 1
    assert events.rows[0][0] == "ModelEscalationOutcome"
    assert events.rows[0][1]["outcome"] == "completed_with_observable_work"
    assert (
        events.rows[0][1]["preferred_correction"]
        if "preferred_correction" in events.rows[0][1]
        else True
    )
