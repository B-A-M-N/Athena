from io import StringIO

import pytest

from athena.acp.adapter import EV_TASK_MESSAGE, _event_from_athena_event
from athena.api.sse import encode_frame
from athena.cli.dual_pane import DualPaneSurface
from athena.cli.activity import VisualActionKind
from athena.cli.layout import Rect
from athena.cli.oi_stream import OIStreamViewer
from athena.cli.native_bridge import native_projection_frame
from athena.presentation.schema import NATIVE_BRIDGE_SCHEMA_VERSION
from athena.cli.projection import ProjectionState
from athena.cli.render.scene import render_scene_lines
from athena.cli.scene import build_oi_scene
from athena.protocol.events import make_event


def _snapshot(state: ProjectionState) -> dict:
    return {
        "status": state.status,
        "message": state.status_message,
        "thinking": state.thinking,
        "active": state.active_operation_id,
        "operations": {
            key: (value.label, value.state, value.execution_id, list(value.output))
            for key, value in state.operations.items()
        },
        "stream": list(state.stream),
        "recent": list(state.recent),
    }


@pytest.mark.asyncio
async def test_same_trace_produces_equivalent_semantics_in_cli_surfaces():
    events = [
        make_event("TaskStarted", {}),
        make_event(
            "CapabilityRequested",
            {"call_id": "call-1", "capability_id": "execute", "arguments": {"code": "pytest -q"}},
        ),
        make_event(
            "ExecutionStarted",
            {"call_id": "call-1", "execution_id": "exec-1", "runtime": "python"},
        ),
        make_event(
            "StdoutChunk",
            {"execution_id": "exec-1", "data": "passed\n"},
        ),
        make_event(
            "CapabilityProgress",
            {"call_id": "call-1", "message": "checking"},
        ),
        make_event("CapabilityCompleted", {"call_id": "call-1"}),
        make_event("TaskCompleted", {}),
    ]
    expected = ProjectionState()
    dual = DualPaneSurface(output=StringIO(), error=StringIO(), interactive=False)
    stream = OIStreamViewer(output=StringIO(), interactive=False)

    for event in events:
        expected.reduce(event.type, event.payload)
        dual._ingest_event(event.type, dict(event.payload))
        await stream.handle_event(event)

    assert _snapshot(dual.projection) == _snapshot(expected)
    assert _snapshot(stream.projection) == _snapshot(expected)


@pytest.mark.asyncio
async def test_rich_event_trace_stays_equivalent_across_cli_frontends():
    """Every CLI projection consumes the same lifecycle facts once.

    The approval request below is the kernel's count-only summary form, so
    this test exercises the paused state without asking an interactive viewer
    to make a new operator decision while replaying the trace.
    """
    events = [
        make_event("TaskStarted", {}),
        make_event(
            "CapabilityRequested",
            {
                "call_id": "call-2",
                "capability_id": "fs",
                "arguments": {"operation": "read", "path": "src/app.py"},
            },
        ),
        make_event("CapabilityStarted", {"call_id": "call-2", "capability_id": "fs"}),
        make_event(
            "ExecutionStarted", {"call_id": "call-2", "execution_id": "exec-2", "runtime": "python"}
        ),
        make_event("StdoutChunk", {"execution_id": "exec-2", "data": "checked\n"}),
        make_event("CapabilityProgress", {"call_id": "call-2", "message": "checking"}),
        make_event(
            "CapabilityCompleted", {"call_id": "call-2", "capability_id": "fs", "output": "ok"}
        ),
        make_event("ChildTaskCreated", {"child_task_id": "child-1", "parent_task_id": "task-1"}),
        make_event(
            "GeneratedCapabilityCreated", {"capability": "generated.parser", "status": "candidate"}
        ),
        make_event("ResearchStarted", {"query": "runtime contract"}),
        make_event("ArtifactCreated", {"call_id": "call-2", "uri": "artifact://report"}),
        make_event("VerificationCompleted", {"criterion": "report exists", "status": "passed"}),
        make_event("ApprovalRequested", {"call_id": "call-approval", "capability_id": "execute"}),
        make_event("ApprovalResolved", {"call_id": "call-approval", "decision": "denied"}),
        make_event("RuntimeStateLost", {"runtime_session_id": "runtime-1"}),
        make_event("TaskCancelled", {}),
    ]
    expected = ProjectionState()
    dual = DualPaneSurface(output=StringIO(), error=StringIO(), interactive=False)
    stream = OIStreamViewer(output=StringIO(), error=StringIO(), interactive=False)

    for event in events:
        expected.reduce(event.type, event.payload)
        dual._ingest_event(event.type, dict(event.payload))
        await stream.handle_event(event)

    assert _snapshot(dual.projection) == _snapshot(expected)
    assert _snapshot(stream.projection) == _snapshot(expected)
    assert dual.projection.operations["call-2"].output[-1] == "ok"
    assert any(
        entity.id == "generated_tool:generated.parser"
        for entity in build_oi_scene(dual.projection, dual.layout.oi).entities
    )


def test_transport_projections_preserve_canonical_event_truth():
    event = make_event(
        "CapabilityCompleted",
        {"call_id": "call-1", "capability_id": "execute", "output": "ok"},
        task_id="task-1",
    )
    projection = ProjectionState()
    projection.reduce(event.type, event.payload)

    sse = encode_frame(event)
    acp = _event_from_athena_event(event, "task-1")

    assert projection.operations["call-1"].state == "complete"
    assert "event: CapabilityCompleted" in sse
    assert '"output": "ok"' in sse
    assert acp.type == EV_TASK_MESSAGE
    assert acp.task_id == "task-1"
    assert acp.payload["capability_id"] == "execute"
    assert acp.payload["output"] == "ok"


def test_native_projection_keeps_multiple_approvals_and_resolves_one():
    projection = ProjectionState()
    projection.reduce(
        "ApprovalRequested",
        {"approval_id": "approval-a", "capability_id": "fs", "scopes": ["call"]},
    )
    projection.reduce(
        "ApprovalRequested",
        {"approval_id": "approval-b", "capability_id": "execute", "scopes": ["task"]},
    )

    frame = native_projection_frame(projection)
    assert [item["approval_id"] for item in frame["attention_items"]] == [
        "approval-a",
        "approval-b",
    ]

    projection.reduce("ApprovalResolved", {"approval_id": "approval-a", "decision": "granted"})
    assert list(projection.pending_approvals) == ["approval-b"]


def test_projection_renders_canonical_determinate_progress():
    projection = ProjectionState()
    projection.reduce(
        "CapabilityRequested",
        {"call_id": "call-progress", "capability_id": "workflow"},
    )
    projection.reduce(
        "CapabilityProgress",
        {
            "call_id": "call-progress",
            "capability_id": "workflow",
            "value": 2,
            "total": 5,
            "unit": "steps",
            "determinate": True,
            "message": "workflow step two complete (2/5)",
        },
    )

    operation = projection.operations["call-progress"]
    assert operation.progress == "2/5"
    assert operation.progress_value == 0.4
    assert operation.progress_determinate is True


def test_restart_loss_is_a_warning_in_the_shared_projection():
    state = ProjectionState()
    state.reduce(
        "RuntimeStateLost",
        {"runtime_session_id": "runtime-1"},
    )

    assert state.status == "WARNING"
    assert "runtime-1" in state.recent[-1][1]


def test_native_bridge_uses_the_same_scene_projection_as_hosted_surfaces():
    state = ProjectionState()
    state.reduce(
        "CapabilityRequested",
        {
            "call_id": "call-native",
            "capability_id": "execute",
            "arguments": {"command": "pytest -q"},
        },
    )
    state.reduce(
        "CapabilityStarted",
        {"call_id": "call-native", "capability_id": "execute"},
    )

    frame = native_projection_frame(state, width=60, height=16)

    assert frame["title"] == "ATHENA OI // GLASS COMPUTE"
    assert frame["status"] == "EXECUTING"
    assert len(frame["oi"]) == 16
    entity = next(item for item in frame["entities"] if item["id"] == "call-native")
    assert entity["kind"] == "operation"
    assert entity["label"] == "execute"
    assert frame["schema_version"] == NATIVE_BRIDGE_SCHEMA_VERSION
    assert frame["semantic_state"] == "test"
    assert frame["current_action"]["kind"] == "test"
    assert frame["current_action"]["query"] == ""
    assert frame["buddy"]["character"] == "owl"
    assert any(item["id"] == "call-native" for item in frame["runtime_entities"])


def test_native_bridge_preserves_current_action_query_context():
    state = ProjectionState()
    state.reduce("ResearchStarted", {"query": "context cache invalidation"})

    frame = native_projection_frame(state)

    assert frame["current_action"]["kind"] == "search"
    assert frame["current_action"]["query"] == "context cache invalidation"
    assert frame["current_action"]["target"] == "context cache invalidation"


def test_native_bridge_projects_approval_as_non_modal_attention_item():
    state = ProjectionState()
    state.reduce(
        "ApprovalRequested",
        {
            "approval_id": "approval-1",
            "capability_id": "fs.write",
            "target": "native/src/render/oi.rs",
            "reason": "workspace mutation",
            "scopes": ["workspace"],
        },
    )

    frame = native_projection_frame(state)

    item = frame["attention_items"][0]
    assert item["kind"] == "approval"
    assert item["requires_action"] is True
    assert item["approval_id"] == "approval-1"
    assert item["scopes"] == ["workspace"]
    assert "native/src/render/oi.rs" in item["summary"]
    assert frame["progress"]["approval"]["capability_id"] == "fs.write"


def test_code_mutation_content_is_projected_to_ansi_and_native_surfaces():
    state = ProjectionState()
    state.reduce(
        "CapabilityRequested",
        {
            "call_id": "call-write",
            "capability_id": "fs",
            "arguments": {
                "operation": "write",
                "path": "src/repair.py",
                "content": "def repair(value):\n    return value.strip()\n",
            },
        },
    )
    state.reduce("CapabilityStarted", {"call_id": "call-write"})
    state.reduce(
        "MutationPrepared",
        {
            "call_id": "call-write",
            "resource": "src/repair.py",
            "operation": "write",
        },
    )
    state.reduce("CapabilityCompleted", {"call_id": "call-write"})

    scene = build_oi_scene(state, Rect(0, 0, 80, 24))
    assert scene.mode is VisualActionKind.CODE
    assert scene.code_view is not None
    assert "return value.strip()" in scene.code_view.text
    assert scene.code_view.mutation_state == "applied"
    ansi = "\n".join(render_scene_lines(state, scene, width=80, height=24, buddy_enabled=False))
    assert "CODE // src/repair.py" in ansi
    assert "return value.strip()" in ansi

    frame = native_projection_frame(state, width=80, height=24)
    assert frame["semantic_state"] == "code"
    assert frame["code_view"]["path"] == "src/repair.py"
    assert "return value.strip()" in frame["code_view"]["text"]
    assert frame["code_view"]["mutation_state"] == "applied"
    # Completed operation remains history/context, not live active identity.


def test_diagnostics_and_verification_are_first_class_projection_facts():
    state = ProjectionState()
    state.reduce(
        "CapabilityRequested",
        {
            "call_id": "call-check",
            "capability_id": "execute",
            "arguments": {"language": "python", "code": "pytest -q"},
        },
    )
    state.reduce(
        "DiagnosticsProduced",
        {
            "call_id": "call-check",
            "diagnostics": [{"path": "src/a.py", "line": 4, "message": "bad value"}],
        },
    )
    state.reduce("VerificationStarted", {"call_id": "call-check"})
    state.reduce(
        "VerificationCheckCompleted",
        {
            "call_id": "call-check",
            "criterion": "tests",
            "status": "failed",
        },
    )
    state.reduce("VerificationCompleted", {"call_id": "call-check", "status": "failed"})

    scene = build_oi_scene(state, Rect(0, 0, 80, 24))
    assert scene.mode is VisualActionKind.VERIFY
    assert scene.diagnostics[0]["message"] == "bad value"
    assert scene.verification_checks[0]["criterion"] == "tests"
    assert state.verification_status == "failed"
    frame = native_projection_frame(state, width=80, height=24)
    assert frame["diagnostics"][0]["path"] == "src/a.py"
    assert frame["verification"]["status"] == "failed"


def test_model_request_failure_is_attention_and_recovers_on_failover():
    state = ProjectionState()
    state.reduce(
        "ModelRequestStarted",
        {"provider": "first", "model": "small", "request_id": "req-1"},
    )
    state.reduce(
        "ModelRequestFailed",
        {
            "provider": "first",
            "model": "small",
            "request_id": "req-1",
            "error": "rate limited",
        },
    )

    assert state.status == "THINKING"
    assert state.semantic_state == VisualActionKind.THINK.value
    assert state.attention is True
    assert build_oi_scene(state, Rect(0, 0, 80, 24)).mode is VisualActionKind.THINK

    state.reduce(
        "ModelRequestStarted",
        {"provider": "fallback", "model": "large", "request_id": "req-2"},
    )
    assert state.model_request_status == "active"
    assert state.active_provider == "fallback"
    assert state.attention is False


def test_capability_failure_is_local_and_next_attempt_clears_attention():
    state = ProjectionState()
    state.reduce("CapabilityStarted", {"call_id": "call-1", "capability_id": "execute"})
    state.reduce(
        "CapabilityFailed",
        {"call_id": "call-1", "capability_id": "execute", "reason": "runtime exited"},
    )

    assert state.status == "EXECUTING"
    assert state.operations["call-1"].state == "failed"
    assert state.attention is True
    assert build_oi_scene(state, Rect(0, 0, 80, 24)).mode is VisualActionKind.EXECUTE

    state.reduce("CapabilityStarted", {"call_id": "call-1", "capability_id": "execute"})
    assert state.operations["call-1"].state == "running"
    assert state.attention is False


def test_child_execution_failure_does_not_replace_task_status():
    state = ProjectionState()
    state.reduce(
        "ExecutionStarted",
        {"call_id": "call-1", "execution_id": "exec-1", "runtime": "python"},
    )
    state.reduce("ExecutionTimedOut", {"execution_id": "exec-1"})

    assert state.status == "EXECUTING"
    assert state.operations["call-1"].state == "timed out"
    assert state.attention is True


def test_successful_execution_does_not_complete_the_parent_task():
    state = ProjectionState()
    state.reduce(
        "ExecutionStarted",
        {"call_id": "call-1", "execution_id": "exec-1", "runtime": "python"},
    )
    state.reduce("ExecutionExited", {"execution_id": "exec-1", "exit_code": 0})

    assert state.status == "EXECUTING"
    assert state.operations["call-1"].state == "complete"

    state.reduce("TaskCompleted", {})
    assert state.status == "SUCCESS"


def test_nonfatal_diagnostics_remain_evidence_without_failing_the_task():
    state = ProjectionState()
    state.reduce("ExecutionStarted", {"call_id": "call-1", "execution_id": "exec-1"})
    state.reduce(
        "DiagnosticsProduced",
        {
            "call_id": "call-1",
            "diagnostics": [{"severity": "warning", "message": "advisory"}],
        },
    )

    assert state.status == "EXECUTING"
    assert state.failure_info.fatal is False


def test_fatal_diagnostics_are_explicitly_marked_as_failure():
    state = ProjectionState()
    state.reduce(
        "DiagnosticsProduced",
        {
            "diagnostics": [{"severity": "error", "fatal": True, "message": "broken"}],
        },
    )

    assert state.status == "FAILURE"
    assert state.failure_info.kind == "diagnostics"
    assert state.failure_info.fatal is True


def test_live_trace_overflow_cue_renders_at_right_edge_for_long_lines():
    """Regression: long LIVE TRACE rows must stay inside the cell aperture.

    When the terminal is narrower than the trace content the renderer must
    (a) fit/truncate the trace line to the aperture width, and (b) place a
    "…" overflow cue on the last trace row at the rightmost column. The cue
    must actually appear — a previous bug used ``overwrite=False`` for the
    cue cell, causing it to silently fail because ``fit_cells`` had already
    filled that column.
    """
    from athena.cli.scene import OIScene

    state = ProjectionState()
    # Seed the shared stream with a line far wider than the aperture.
    long_text = "x" * 80
    state.feed_stream(long_text)
    state.seal_stream()

    scene = OIScene(
        viewport=Rect(0, 0, 40, 24),
        status="ok",
        title="TEST",
        mode=VisualActionKind.IDLE,
    )

    lines = render_scene_lines(
        state,
        scene,
        width=40,
        height=24,
        buddy_enabled=False,
    )

    # Find the LIVE TRACE section (it appears near the bottom).
    trace_idx = None
    for i, line in enumerate(lines):
        if "LIVE TRACE" in line:
            trace_idx = i
            break

    assert trace_idx is not None, "LIVE TRACE header not found in output"

    # The row immediately after LIVE TRACE must start with the pipe character.
    trace_row = lines[trace_idx + 1]
    assert trace_row.startswith("\u2502 "), f"trace row should start with '│ ': {trace_row!r}"

    # The overflow cue "…" must be at the very last column of the last
    # trace row (second trace line).  The last two rows of the output are
    # the two trace lines.
    assert len(lines) >= trace_idx + 3
    last_trace = lines[trace_idx + 2]
    assert last_trace.endswith("\u2026"), (
        f"Overflow cue '…' missing at right edge. "
        f"Last trace row: {last_trace!r} (width={len(last_trace)})"
    )

    # The total line width must not exceed the aperture width.
    for line in lines:
        assert len(line) <= 40, f"Line exceeds aperture: {line!r} (len={len(line)})"


def test_projection_retains_bounded_runtime_entities_and_partial_output():
    state = ProjectionState()
    for index in range(140):
        task_id = f"task-{index}"
        state.reduce("TaskCreated", {"task_id": task_id, "objective": task_id})
        state.reduce("TaskCompleted", {"task_id": task_id})
    for index in range(300):
        execution_id = f"execution-{index}"
        state.reduce("ExecutionStarted", {"execution_id": execution_id, "runtime": "python"})
        state.reduce("ExecutionExited", {"execution_id": execution_id, "exit_code": 0})
    for index in range(80):
        state.reduce(
            "VerificationCheckCompleted",
            {"criterion": f"check-{index}", "status": "passed"},
        )

    state.feed_stream("x" * (64 * 1024))

    assert len(state.tasks) == 128
    assert len(state.executions) == 256
    assert len(state.verification_checks) == 64
    assert len(state.stream_partial) <= 32 * 1024
    assert "truncated" in state.stream_partial


def test_workspace_tree_is_bounded_to_aperture_and_exposes_truthful_node_overflow_label():
    """Regression: an overlong workspace tree must fit inside the tree aperture and
    expose a truthful ``[N nodes]`` overflow/scroll affordance when the number of
    flattened tree rows exceeds the available row budget (height - 3).
    """
    from athena.cli.scene import OIScene, TreeNode
    from athena.cli.render.scene import render_scene_lines

    state = ProjectionState()

    # Build 60 flat workspace-tree nodes — far more than the ~20 row budget for
    # a height=24 aperture.  Each has a long label so we can confirm fit_cells
    # clamping works on the individual rows.
    workspace_tree: list[TreeNode] = []
    for i in range(60):
        workspace_tree.append(
            TreeNode(
                id=f"res-{i}",
                kind="resource",
                label=f"{'x' * 25}-file-{i:04d}",
                status="complete",
                children=(),
            )
        )

    scene = OIScene(
        viewport=Rect(0, 0, 50, 24),
        status="ok",
        title="TEST",
        mode=VisualActionKind.IDLE,
        workspace_tree=tuple(workspace_tree),
    )

    width, height = 50, 24
    split = max(width // 2, 18)  # 25
    tree_col_width = split - 1  # 24

    lines = render_scene_lines(
        state,
        scene,
        width=width,
        height=height,
        buddy_enabled=False,
    )

    # Invariant 1: no line exceeds the aperture width
    for idx, line in enumerate(lines):
        assert len(line) <= width, (
            f"Line {idx} exceeds aperture width {width}: len={len(line)} — {line!r}"
        )

    # Invariant 2: WORKSPACE MAP header in left half, bounded
    header_idx = None
    for idx, line in enumerate(lines):
        if "WORKSPACE MAP" in line:
            header_idx = idx
            break
    assert header_idx is not None, "WORKSPACE MAP header not found"

    header_line = lines[header_idx]
    split_pos = split
    left_header = header_line[:split_pos] if split_pos <= len(header_line) else header_line
    assert len(left_header.rstrip()) <= tree_col_width, (
        f"Left header exceeds tree column width: {left_header!r}"
    )

    # Invariant 3: tree rows fit inside the tree column width
    tree_start_row = header_idx + 1
    tree_rows_in_output = []
    for idx in range(tree_start_row, header_idx + 1 + 24):
        if idx < len(lines):
            tree_rows_in_output.append((idx, lines[idx]))

    assert len(tree_rows_in_output) > 1, (
        f"Expected multiple tree rows; got {len(tree_rows_in_output)}"
    )

    for row_idx, line in tree_rows_in_output:
        left_part = line[:split_pos] if split_pos <= len(line) else line
        assert len(left_part.rstrip()) <= tree_col_width, (
            f"Row {row_idx} tree content exceeds column width: {left_part!r}"
        )

    # Invariant 4: truthful [60 nodes] overflow label present
    found_label = False
    for row_idx, line in tree_rows_in_output:
        left_part = line[:split_pos] if split_pos <= len(line) else line
        stripped = left_part.rstrip()
        if stripped == "[60 nodes]" or stripped.endswith("[60 nodes]"):
            found_label = True
            break

    assert found_label, (
        f"[60 nodes] overflow label not found. "
        f"Lines: {[line_text for _, line_text in tree_rows_in_output]}"
    )


def test_native_projection_frame_preserves_buddy_character_owl():
    """Ensure the canonical character='owl' survives the Python→Rust bridge."""
    from athena.cli.native_bridge import native_projection_frame

    state = ProjectionState()
    frame = native_projection_frame(state)

    assert frame["buddy"]["character"] == "owl"
    assert frame["buddy"]["state"] == "idle"  # scene.mode.value, not state.status
    assert isinstance(frame["buddy"]["anchor"], str)


def test_native_projection_frame_custom_character_serializes():
    """A non-default character must be preserved through the bridge."""
    from athena.cli.native_bridge import native_projection_frame

    state = ProjectionState()
    frame = native_projection_frame(state, character="cat")

    assert frame["buddy"]["character"] == "cat"


def test_native_projection_bridge_carries_bounded_semantic_conversation():
    state = ProjectionState()
    frame = native_projection_frame(
        state,
        conversation=[
            {"id": 7, "role": "user", "text": "inspect workspace"},
            {"id": 8, "role": "assistant", "text": "two rendering problems"},
        ],
    )
    assert frame["schema_version"] == NATIVE_BRIDGE_SCHEMA_VERSION
    assert frame["conversation"] == [
        {"id": 7, "role": "user", "text": "inspect workspace"},
        {"id": 8, "role": "assistant", "text": "two rendering problems"},
    ]


def test_native_projection_bridge_limits_conversation_to_128_messages():
    state = ProjectionState()
    messages = [
        {"id": index, "role": "user" if index % 2 else "assistant", "text": f"m{index}"}
        for index in range(1, 200)
    ]
    frame = native_projection_frame(state, conversation=messages)
    assert len(frame["conversation"]) == 128
    assert frame["conversation"][0]["id"] == 72
    assert frame["conversation"][-1]["id"] == 199


def test_native_projection_frame_model_request_fields_present():
    """The model_request section of the frame must contain the expected keys."""
    from athena.cli.native_bridge import native_projection_frame

    state = ProjectionState()
    state.feed_stream("test line")
    state.seal_stream()

    frame = native_projection_frame(state)

    mr = frame["model_request"]
    assert "provider" in mr
    assert "model" in mr
    assert "role" in mr
    assert "request_id" in mr
    assert "status" in mr


def test_native_projection_bridge_emits_one_visual_mode_and_failure_envelope():
    state = ProjectionState()
    state.reduce(
        "TaskFailed",
        {
            "reason": "no eligible model for the request",
            "stage": "model_routing",
        },
    )

    frame = native_projection_frame(state)

    assert frame["visual_mode"] == "failure"
    assert frame["semantic_state"] == frame["visual_mode"]
    assert frame["failure"] == {
        "reason": "no eligible model for the request",
        "stage": "model_routing",
        "kind": "model_routing",
        "code": "",
        "fatal": True,
    }


def test_self_host_phase_is_preserved_as_native_semantic_state():
    state = ProjectionState()
    for phase in ("PLAN", "PATCH", "PROVE", "REVIEW", "REFEREE", "PROMOTION"):
        state.reduce("SelfHostPhaseChanged", {"phase": phase})
        frame = native_projection_frame(state)
        assert state.self_host_phase == phase
        assert frame["self_host_phase"] == phase


def test_write_native_projection_forwards_conversation():
    import json
    from io import StringIO

    from athena.cli.native_bridge import write_native_projection

    output = StringIO()
    write_native_projection(
        output,
        ProjectionState(),
        conversation=[
            {"id": 1, "role": "user", "text": "hello"},
            {"id": 2, "role": "assistant", "text": "hi"},
        ],
    )
    assert json.loads(output.getvalue())["conversation"] == [
        {"id": 1, "role": "user", "text": "hello"},
        {"id": 2, "role": "assistant", "text": "hi"},
    ]


def test_write_native_projection_outputs_valid_json_with_owl():
    """write_native_projection must emit parseable JSON with character='owl'."""
    from io import StringIO

    from athena.cli.native_bridge import write_native_projection

    state = ProjectionState()
    state.feed_stream("hello")
    state.seal_stream()

    buf = StringIO()
    write_native_projection(buf, state)
    output = buf.getvalue()

    import json

    frame = json.loads(output)
    assert frame["buddy"]["character"] == "owl"
    assert "layout" not in frame


def test_runtime_tree_keeps_task_operation_and_execution_hierarchy():
    state = ProjectionState()
    state.reduce("TaskStarted", {}, task_id="task-1")
    state.reduce(
        "CapabilityRequested",
        {"call_id": "call-1", "capability_id": "execute"},
        task_id="task-1",
    )
    state.reduce(
        "ExecutionStarted",
        {"call_id": "call-1", "execution_id": "exec-1", "runtime": "python"},
        task_id="task-1",
    )

    scene = build_oi_scene(state, Rect(0, 0, 80, 24))
    frame = native_projection_frame(state)
    by_id = {node.id: node for node in scene.entities}

    assert by_id["execution:exec-1"].metadata["parent_id"] == "call-1"
    runtime = frame["runtime_tree"]
    assert runtime[0]["id"] == "task:task-1"
    assert runtime[0]["children"][0]["id"] == "operation:call-1"
    assert runtime[0]["children"][0]["children"][0]["id"] == "execution:exec-1"


def test_learning_activity_is_separate_from_recent_task_activity():
    state = ProjectionState()

    state.reduce("MemoryCandidateCreated", {})
    state.reduce("SkillCandidateCreated", {})
    state.reduce("SkillActivated", {})
    state.reduce("MutationRecorded", {})

    recent_text = [text for _, text in state.recent]
    maintenance_text = [text for _, text in state.maintenance]
    assert recent_text == ["Mutation applied"]
    assert maintenance_text == [
        "Memory candidate recorded",
        "Skill candidate recorded",
        "Skill activated",
    ]


def test_background_and_repair_attention_do_not_create_terminal_task_failure():
    state = ProjectionState()
    state.reduce("TaskStarted", {"task_id": "task-1"})
    state.reduce("BackgroundTaskFailed", {"task_id": "child-1"})

    assert state.status == "THINKING"
    assert state.attention is True
    assert state.failure_info.fatal is False
    assert state.status_message == "Background work failed."

    state.reduce("ModelRequestStarted", {"provider": "fixture", "model": "fixture-model"})

    assert state.status == "THINKING"
    assert state.attention is False
    assert state.failure_info.fatal is False

    state = ProjectionState()
    state.reduce("TaskStarted", {"task_id": "task-2"})
    state.reduce("CapabilityStarted", {"call_id": "call-2", "capability_id": "fs"})

    assert state.status == "EXECUTING"

    state.reduce("ToolInputCorrectionExhausted", {"call_id": "call-2"})

    assert state.status == "EXECUTING"
    assert state.attention is True
    assert state.failure_info.fatal is False
    assert state.status_message == "Tool repair budget exhausted"

    state.reduce("ModelRequestStarted", {"provider": "fixture", "model": "fixture-model"})

    assert state.status == "THINKING"
    assert state.attention is False


def test_capability_decision_and_work_graph_are_projected_as_dismissible_diagnostics():
    from athena.presentation.projection import ProjectionState

    state = ProjectionState()
    state.reduce(
        "CapabilityDecision",
        {
            "decisions": [
                {
                    "capability_id": "parser.ast.compare",
                    "disposition": "unavailable",
                    "reason": "not in effective inventory",
                    "evidence": ["preflight:unknown_capability"],
                    "readiness": {"policy": "allowed"},
                    "policy_reason": "scope",
                    "generated_tool_proof": {"status": "candidate"},
                    "outcome": "pending",
                }
            ]
        },
    )
    state.reduce(
        "WorkGraphUpdated",
        {
            "digest": "abc123",
            "graph": {"task_id": "t1", "revision": 2, "nodes": []},
        },
    )
    assert state.capability_decisions
    assert state.diagnostics[-2]["kind"] == "capability_decisions"
    assert state.diagnostics[-2]["dismissible"] is True
    assert state.diagnostics[-1] == {
        "kind": "work_graph",
        "title": "Work graph",
        "dismissible": True,
        "digest": "abc123",
        "graph": {"task_id": "t1", "revision": 2, "nodes": []},
    }
