//! Semantic scene helpers and golden tests.

use super::layout::SceneLayout;
#[cfg(test)]
use super::*;
use crate::render::primitives::{draw_line, draw_rect, draw_round_outline};
use crate::render::theme::{FAILURE, SUCCESS};
use crate::{Projection, VisualMode};

/// The band at the top of the body that `draw_chrome` owns.
///
/// The chrome's secondary context line runs across the full width there. A
/// scene's own subject line belongs *below* it; drawn at the top of the stage
/// the two sat on the same rows and neither was readable, which is how the
/// Code panel's file identity ended up overprinted by the operation's context.
pub(crate) const CONTEXT_BAND: f32 = 12.0;

pub(crate) fn check_status(check: &serde_json::Value) -> &str {
    if check.get("passed").and_then(serde_json::Value::as_bool) == Some(true) {
        return "passed";
    }
    if check.get("passed").and_then(serde_json::Value::as_bool) == Some(false) {
        return "failed";
    }
    check
        .get("status")
        .or_else(|| check.get("state"))
        .and_then(serde_json::Value::as_str)
        .map(|status| {
            match status
                .to_ascii_lowercase()
                .replace(['-', ' '], "_")
                .as_str()
            {
                // Terminal success.
                "pass" | "passed" | "complete" | "completed" | "ok" | "success" | "succeeded" => {
                    "passed"
                }
                // Terminal failure.
                "fail" | "failed" | "failure" | "error" | "errored" => "failed",
                // Explicit non-executing states are *not* activity.
                "queue" | "queued" | "pending" | "awaiting" | "awaiting_approval" | "skipped"
                | "skip" | "cancel" | "cancelled" | "canceled" | "ignored" | "unknown" => "pending",
                // Only explicitly in-flight evidence may animate.
                "run" | "running" | "active" | "in_flight" | "in_progress" | "executing" => {
                    "running"
                }
                _ => "pending",
            }
        })
        .unwrap_or("pending")
}

// ---------------------------------------------------------------------------
// Individual semantic scenes
// ---------------------------------------------------------------------------

/// Draw the idle scene.
///
/// # The node is gone
///
/// This drew a single pulsing circle at the centre of the stage with no
/// projection referent - not a status, not an object, not a count. It was the
/// last of the "circles floating around" vocabulary, and it was the most
/// prominent thing in the scene: a lone mark in the middle of an otherwise
/// empty world, animating for no stated reason.
///
/// In idle there is nothing to report. The ambient world and the character are
/// the scene, and a mark that means nothing dilutes both. The frame's own
/// content is drawn by the caller; this returns the stage to it.
pub(crate) fn draw_idle_scene(
    _projection: &Projection,
    _layout: &SceneLayout,
    _color: (f32, f32, f32),
    _phase: f32,
) {
    // Nothing to draw. See above.
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_execute_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    _mode: VisualMode,
    surface_plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &crate::render::oi::target::OiTarget,
) {
    // The operation is named, not implied by a graph (audit item 14).
    //
    // The previous version drew circles for runtime entities and a halo around
    // the active one, which was a topology of packets that said "something is
    // running" but not *what*. The operation monitor already carries the
    // command, target, state, progress and output; a graph and a halo are a
    // second representation of the same activity with no operator benefit.
    // The graph is an explicit inspectable view, not ambient scenery.
    if let Some(operation) = projection.active_operation.as_ref() {
        let subject = if !operation.target.is_empty() {
            super::surfaces::tail(&operation.target, 44)
        } else if !operation.label.is_empty() {
            super::surfaces::tail(&operation.label, 44)
        } else {
            String::new()
        };
        if !subject.is_empty() {
            // The subject routes through the atlas path, which records the
            // span on the same contract as the bitmap fallback.
            super::text_raster::atlas_draw_and_record(
                render_target,
                (layout.stage.x + 2.0, layout.stage.y + CONTEXT_BAND),
                &subject,
                (color.0 * 0.9, color.1 * 0.9, color.2 * 0.9),
                layout.stage.right(),
                1.0,
                super::surfaces::TextRole::Subject,
            );
        }
    }
    let _ = (phase, surface_plan);
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_failure_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    entrance: f32,
    render_target: &crate::render::oi::target::OiTarget,
) {
    let red = crate::render::theme::rgb(FAILURE);
    let dim_red = (red.0 * 0.38, red.1 * 0.38, red.2 * 0.38);
    let cx = layout.stage.x + layout.stage.width * 0.38;
    let cy = layout.stage.y + layout.stage.height * 0.48;
    // The recoil is a one-shot: the fracture snaps over and then holds. It was
    // a `/ 0.24` of a looping phase, so a phase that never advanced left the
    // fracture permanently offset and a phase that wrapped mid-recoil snapped
    // it back. The entrance is bounded, monotonic and stops.
    let shift = 1.0 * (1.0 - entrance.clamp(0.0, 1.0));
    // A fracture *line*, not a dot.
    //
    // The line is the crack; the dot beside it named nothing - no object, no
    // count, no status. The scene's information is the diagnostic text below,
    // which names the file and the reason.
    draw_rect(cx - 14.0 + shift, cy - 12.0, 2.0, 24.0, dim_red);
    draw_rect(cx - 14.0 + shift, cy - 1.0, 12.0, 2.0, dim_red);
    let title = if projection.failure.kind == "model_routing" {
        "MODEL ROUTE FAILED"
    } else {
        "TASK FAILED"
    };
    let reason = projection.failure.reason.lines().next().unwrap_or("");
    let detail = if projection.failure.stage.is_empty() {
        reason.to_owned()
    } else if reason.is_empty() {
        projection.failure.stage.clone()
    } else {
        format!("{} · {}", projection.failure.stage, reason)
    };
    // The title is drawn at twice the scene's text size, so it needs the
    // scaled path - with the role, so the gate can still tell what kind of
    // span it is.
    // Title and detail route through the atlas path; the title's 2x scale is
    // a geometric quad scale of the same atlas alpha, not a second face.
    super::text_raster::atlas_draw_and_record(
        render_target,
        (layout.world.x + 14.0, layout.world.y + 10.0),
        title,
        red,
        layout.world.right() - 14.0,
        STATUS_TEXT_SCALE,
        super::surfaces::TextRole::Status,
    );
    if !detail.is_empty() {
        super::text_raster::atlas_draw_and_record(
            render_target,
            (layout.world.x + 14.0, layout.world.y + 26.0),
            &detail,
            (0.86, 0.90, 0.94),
            layout.world.right() - 14.0,
            DETAIL_TEXT_SCALE,
            super::surfaces::TextRole::Content,
        );
    }
    // The diagnostic's own location, drawn.
    //
    // A failure that names only its stage is not a diagnosis: the operator
    // needs the file and the line, and they have to be *on screen* to be
    // useful. This was previously a `publish()` call with no draw behind it -
    // the exact defect this surface is being rebuilt to remove, and it is worth
    // naming: the string was in the telemetry log the gate read while the
    // pixels contained no location at all.
    if let Some(diagnostic) = projection.diagnostics.first() {
        let location = super::surfaces::diagnostic_location(diagnostic);
        if !location.is_empty() {
            // The diagnostic location routes through the atlas path, which
            // records the span on the same contract as the bitmap fallback.
            super::text_raster::atlas_draw_and_record(
                render_target,
                (layout.world.x + 14.0, layout.world.y + 40.0),
                &location,
                (color.0 * 0.75, color.1 * 0.75, color.2 * 0.75),
                layout.world.right() - 14.0,
                1.0,
                super::surfaces::TextRole::Subject,
            );
        }
    }
}

/// The completion seal: a bounded entrance, then a held result.
///
/// This is the single most important thing the scene has to show, and it never
/// visibly happened. `VisualMode::is_animated` reported `false` for Success,
/// so nothing requested frames, so `AnimationState` was reset entering the mode
/// and never advanced - and the phase-driven pulse was frozen at its initial
/// value for as long as the mode was on screen. The tick appeared at full size
/// with no sense of arriving.
///
/// Now the entrance is a bounded one-shot on the mode's own clock. It plays for
/// `ENTRANCE_SECONDS` and then holds, and the frame loop stops asking for
/// frames once it settles.
pub(crate) fn draw_success_scene(layout: &SceneLayout, _color: (f32, f32, f32), entrance: f32) {
    let green = crate::render::theme::rgb(SUCCESS);
    let cx = layout.stage.x + layout.stage.width * 0.5;
    let cy = layout.stage.y + layout.stage.height * 0.45;
    let progress = entrance.clamp(0.0, 1.0);
    // The seal draws itself: the ring closes and the tick sweeps, both on the
    // same bounded progress, so the result arrives rather than blinks into
    // being. Past the entrance both hold at their final value.
    let lit = 0.55 + 0.45 * progress;
    // The tick, and the rule that underlines it, are the result. The
    // surrounding disc was decoration: a filled circle that meant "something
    // completed" with nothing in it, and a filled shape at that size is the
    // heaviest mark on the screen - the scene's loudest element carrying the
    // least information.
    draw_round_outline(
        cx - 16.0,
        cy - 16.0,
        32.0,
        32.0,
        (
            green.0 * lit * 0.7,
            green.1 * lit * 0.7,
            green.2 * lit * 0.7,
        ),
    );
    // The tick sweeps in on the same progress rather than appearing whole.
    let (x0, y0) = (cx - 12.0, cy + 2.0);
    let (x1, y1) = (cx - 2.0, cy + 12.0);
    let (x2, y2) = (cx + 14.0, cy - 8.0);
    let first = (progress / 0.5).clamp(0.0, 1.0);
    draw_line(
        x0,
        y0,
        x0 + (x1 - x0) * first,
        y0 + (y1 - y0) * first,
        green,
    );
    let second = ((progress - 0.5) / 0.5).clamp(0.0, 1.0);
    if second > 0.0 {
        draw_line(
            x1,
            y1,
            x1 + (x2 - x1) * second,
            y1 + (y2 - y1) * second,
            green,
        );
    }
}
const DETAIL_TEXT_SCALE: f32 = 1.0;
const STATUS_TEXT_SCALE: f32 = 2.0;

#[cfg(test)]
mod tests {
    use super::{
        AttentionAction, BuddyMotion, OiTarget, SCENE_HEIGHT, SCENE_WIDTH, VisualMode,
        attention_hit_map, buddy_anchor_is_clear, buddy_target, motion_position, scene_safe_area,
    };
    use crate::ProjectionEntity;
    // What a scene *claims* lives beside the drawing code now, so a change to
    // how a scene looks cannot quietly change what it reports. The tests assert
    // against both.
    use super::motion::move_may_ease;
    use crate::render::oi::scenes_semantic::{SemanticSceneSnapshot, semantic_scene_snapshot};
    use crate::{
        AnimationState, ProjectionAction, ProjectionBuddy, ProjectionCodeView,
        ProjectionDiagnostic, ProjectionOperation, ProjectionVerification,
    };
    use crate::{Projection, ProjectionAttention};
    use athena_terminal::PixelRect;
    use std::cell::RefCell;
    use std::collections::BTreeMap;

    fn disabled_oi_target() -> OiTarget {
        OiTarget {
            info_framebuffer: 0,
            info_texture: 0,
            glyph_atlas: None,
            enabled: false,
            buddy_motion: RefCell::new(BuddyMotion::default()),
            posture: RefCell::new(
                crate::render::oi::buddy_choreography::BuddyChoreography::default(),
            ),
        }
    }

    /// The composition the frame would have resolved for this projection.
    ///
    /// The render path resolves the composition once and hands it to
    /// positioning, drawing and the gates together, so a test that asks where
    /// the character will be must ask with the same composition the frame would
    /// have used. Composing a *different* one here is how a test ends up
    /// asserting against geometry the renderer never saw.
    /// The frame's layout and composition, resolved together.
    ///
    /// Returned as a pair because both are needed: a test that asked for the
    /// position with one composition and the legality with another could not
    /// tell whether the position was legal where it would actually be drawn.
    fn composition_for(
        projection: &Projection,
    ) -> (
        super::layout::SceneLayout,
        super::composition::SceneComposition,
    ) {
        let (_, layout, composition) = super::motion::compose_for(
            projection,
            scene_safe_area(projection.attention_items.len()).unobscured_right,
        );
        (layout, composition)
    }

    fn entity(id: &str, kind: &str, label: &str, status: &str) -> ProjectionEntity {
        ProjectionEntity {
            id: id.to_owned(),
            kind: kind.to_owned(),
            label: label.to_owned(),
            status: status.to_owned(),
            ..ProjectionEntity::default()
        }
    }

    fn buddy(state: &str, anchor: &str, status: &str) -> ProjectionBuddy {
        ProjectionBuddy {
            state: state.to_owned(),
            anchor: anchor.to_owned(),
            status: status.to_owned(),
            character: "owl".to_owned(),
        }
    }

    fn operation(id: &str, action: &str, state: &str) -> ProjectionOperation {
        ProjectionOperation {
            id: id.to_owned(),
            label: action.to_owned(),
            operation: action.to_owned(),
            action_kind: action.to_owned(),
            state: state.to_owned(),
            ..ProjectionOperation::default()
        }
    }

    fn action(kind: &str) -> ProjectionAction {
        ProjectionAction {
            kind: kind.to_owned(),
            label: kind.to_owned(),
            ..ProjectionAction::default()
        }
    }

    fn semantic_fixture(name: &str) -> Projection {
        let mut projection = Projection {
            semantic_state: name.to_owned(),
            status: name.to_ascii_uppercase(),
            ..Projection::default()
        };
        match name {
            "idle" => {
                projection.buddy = Some(buddy("IDLE", "center", "ready"));
            }
            "thinking" => {
                projection.entities = vec![entity("plan", "task", "form plan", "active")];
                projection.active_operation = Some(operation("op-thinking", "think", "running"));
                projection.buddy = Some(buddy("THINKING", "center", "reasoning"));
            }
            "search" => {
                projection.entities = vec![
                    entity("workspace", "operation", "workspace", "active"),
                    entity("native", "task", "native.rs", "active"),
                ];
                projection.active_operation = Some(operation("op-search", "search", "running"));
                projection.current_action = Some(action("search"));
                projection.buddy = Some(buddy("SEARCHING", "left", "active"));
            }
            "inspect" => {
                projection.entities = vec![entity("workspace", "workspace", "workspace", "active")];
                projection.active_operation = Some(operation("op-inspect", "inspect", "running"));
                projection.current_action = Some(action("inspect"));
                projection.buddy = Some(buddy("INSPECTING", "left", "active"));
            }
            "read" => {
                projection.entities = vec![entity("native", "file", "native.rs", "reading")];
                projection.active_operation = Some(operation("op-read", "read", "running"));
                projection.current_action = Some(action("read"));
                projection.code_view = Some(ProjectionCodeView {
                    path: "native/src/main.rs".to_owned(),
                    language: "rust".to_owned(),
                    lines: vec!["fn main() {".to_owned(), "    run();".to_owned()],
                    ..ProjectionCodeView::default()
                });
                projection.buddy = Some(buddy("READING", "left", "active"));
            }
            "code" => {
                projection.entities = vec![entity("native", "file", "native.rs", "active")];
                projection.active_operation = Some(operation("op-code", "code", "running"));
                projection.current_action = Some(action("code"));
                projection.code_view = Some(ProjectionCodeView {
                    path: "native/src/main.rs".to_owned(),
                    language: "rust".to_owned(),
                    diff: vec!["+    render();".to_owned()],
                    mutation_state: "working".to_owned(),
                    ..ProjectionCodeView::default()
                });
                projection.buddy = Some(buddy("CODING", "right", "active"));
            }
            "execute" => {
                projection.entities = vec![
                    entity("execute", "task", "run command", "running"),
                    entity("child", "operation", "cargo test", "active"),
                ];
                let mut op = operation("op-execute", "execute", "running");
                op.progress = "halfway".to_owned();
                op.progress_value = Some(0.5);
                op.progress_determinate = true;
                projection.active_operation = Some(op);
                projection.current_action = Some(action("execute"));
                projection.buddy = Some(buddy("EXECUTING", "right", "active"));
            }
            "test" => {
                projection.entities = vec![entity("test-run", "task", "test suite", "running")];
                projection.active_operation = Some(operation("op-test", "test", "running"));
                projection.current_action = Some(action("test"));
                projection.verification = ProjectionVerification {
                    status: "RUNNING".to_owned(),
                    checks: vec![
                        serde_json::json!({"id":"unit","status":"passed"}),
                        serde_json::json!({"id":"integration","status":"running"}),
                    ],
                };
                projection.buddy = Some(buddy("TESTING", "right", "active"));
            }
            "verify" => {
                projection.entities = vec![entity("verify", "task", "release proof", "passed")];
                projection.active_operation = Some(operation("op-verify", "verify", "complete"));
                projection.current_action = Some(action("verify"));
                projection.verification = ProjectionVerification {
                    status: "PASSED".to_owned(),
                    checks: vec![
                        serde_json::json!({"id":"unit","status":"passed"}),
                        serde_json::json!({"id":"release","status":"passed"}),
                    ],
                };
                projection.buddy = Some(buddy("VERIFYING", "right", "checking"));
            }
            "approval" => {
                projection.entities =
                    vec![entity("write", "operation", "write workspace", "approval")];
                projection.active_operation = Some(operation("op-approval", "execute", "paused"));
                projection.current_action = Some(action("approval"));
                projection.attention_items = vec![ProjectionAttention {
                    id: "approval:apr-1".to_owned(),
                    approval_id: "apr-1".to_owned(),
                    kind: "approval".to_owned(),
                    severity: "warning".to_owned(),
                    requires_action: true,
                    scopes: vec!["call".to_owned(), "task".to_owned()],
                    ..ProjectionAttention::default()
                }];
                projection.buddy = Some(buddy("APPROVAL", "left", "paused"));
            }
            "failure" => {
                projection.entities = vec![
                    entity("failed-call", "operation", "compile", "failed"),
                    entity("unrelated-success", "task", "lint", "success"),
                ];
                projection.active_operation = Some(operation("op-failure", "execute", "failed"));
                projection.current_action = Some(action("execute"));
                projection.diagnostics = vec![ProjectionDiagnostic {
                    path: "src/main.rs".to_owned(),
                    line: Some(42),
                    message: "compile error".to_owned(),
                    severity: "error".to_owned(),
                    ..ProjectionDiagnostic::default()
                }];
                projection.attention_items = vec![ProjectionAttention {
                    id: "event:failure".to_owned(),
                    kind: "notification".to_owned(),
                    severity: "failure".to_owned(),
                    ..ProjectionAttention::default()
                }];
                projection.buddy = Some(buddy("FAILURE", "right", "blocked"));
            }
            "recover" => {
                projection.entities = vec![
                    entity("failed-call", "operation", "compile", "failed"),
                    entity("recovery", "task", "recover workspace", "active"),
                ];
                projection.active_operation = Some(operation("op-recover", "recover", "running"));
                projection.current_action = Some(action("recover"));
                projection.buddy = Some(buddy("RECOVERING", "right", "repairing"));
            }
            "success" => {
                projection.entities = vec![entity("execute", "operation", "release", "success")];
                projection.active_operation = Some(operation("op-success", "execute", "complete"));
                projection.current_action = Some(action("success"));
                projection.verification = ProjectionVerification {
                    status: "PASSED".to_owned(),
                    checks: vec![serde_json::json!({"id":"release","status":"passed"})],
                };
                projection.buddy = Some(buddy("SUCCESS", "right", "complete"));
            }
            _ => panic!("unknown semantic fixture {name}"),
        }
        projection
    }

    #[test]
    fn buddy_motion_eases_from_fixed_origin_to_target() {
        let motion = BuddyMotion {
            cut: false,
            initialized: true,
            mode: VisualMode::Search,
            from: (10.0, 20.0),
            current: (10.0, 20.0),
            target: (110.0, 80.0),
            started_at: 2.0,
        };
        assert_eq!(motion_position(&motion, 2.0), (10.0, 20.0));
        assert_eq!(motion_position(&motion, 2.36), (110.0, 80.0));
        let midpoint = motion_position(&motion, 2.18);
        assert!(midpoint.0 > 10.0 && midpoint.0 < 110.0);
        assert!(midpoint.1 > 20.0 && midpoint.1 < 80.0);
    }

    #[test]
    fn dagoal_temporal_fixtures_are_fixed_timestamped_and_safe() {
        let fixtures = [
            "idle", "thinking", "search", "read", "code", "execute", "test", "verify", "approval",
            "failure", "success",
        ];
        let timestamps = [0.0_f32, 0.10, 0.36, 0.42, 0.70];
        for (sequence, name) in fixtures.into_iter().enumerate() {
            let projection = semantic_fixture(name);
            let mode = VisualMode::from_projection(&projection);
            let mut animation = AnimationState::default();
            animation.observe(mode.as_str().to_owned(), sequence as u64);
            assert_eq!(animation.elapsed, 0.0, "{name} must enter at t=0");
            assert_eq!(
                animation.transition_progress, 0.0,
                "{name} must enter at t=0"
            );

            let mut prior = 0.0;
            for timestamp in timestamps {
                animation.advance(timestamp - prior);
                prior = timestamp;
                if mode.is_active() && timestamp > 0.0 {
                    // The clock a scene is handed is a *cycle*, so it is always
                    // defined and always in range. What used to be asserted here
                    // was that `channel(mode)` was positive, which only proved
                    // the mode produced some activity; the property that matters
                    // is that the input is a well-formed cycle no matter which
                    // mode asked for it, and that is asserted in
                    // `render::timeline`.
                    assert!(
                        (0.0..=1.0).contains(&animation.elapsed),
                        "{name} has a negative activity age at t={timestamp}"
                    );
                }
            }
            if matches!(mode, VisualMode::Approval | VisualMode::Failure) {
                assert!(!mode.is_animated(&Projection {
                    animation: animation.clone(),
                    ..projection.clone()
                }));
            }

            let safe_area = scene_safe_area(projection.attention_items.len());
            let full_right = SCENE_WIDTH - 8.0;
            assert!(safe_area.unobscured_right <= full_right);
            if let Some(rail) = safe_area.attention_rail {
                assert!(rail.x >= 0.0 && rail.y >= 0.0);
                assert!(rail.right() <= SCENE_WIDTH && rail.bottom() <= SCENE_HEIGHT);
                // The rail is flush to the scene's right edge by design - it is
                // a right-edge rail, and `unobscured_right` is the full safe
                // area. Asserting the rail ends short of that asserted a
                // property the layout never had.
                assert!(rail.right() <= SCENE_WIDTH);
            }
            // Composed once, and the same composition is used for the
            // placement and the legality check. A test that composed a
            // different frame for each of the two could not tell whether the
            // position was legal where it would actually be drawn.
            let (frame_layout, frame_composition) = composition_for(&projection);
            // `None` means the scene has no legal slot at any scale the
            // character can actually be drawn at, which is a real answer: the
            // content is what survives. What must hold whenever a slot *is*
            // found is that it is legal where it will be drawn.
            if let Some(target) = buddy_target(&projection, mode, &frame_layout, &frame_composition)
            {
                assert!(
                    buddy_anchor_is_clear(target, &frame_composition),
                    "{name}: Buddy was placed at {target:?} over content"
                );
            }

            let snapshot = semantic_scene_snapshot(&projection);
            // The focal object is what the operator can see, not a name for a
            // kind of drawing. It previously asserted `ends_with("-packets")`
            // for the execution modes, which certified a decoration: the scene
            // drew packets, but the operator could not tell what was running.
            // It now has to name the operation the projection reported.
            if matches!(
                mode,
                VisualMode::Execute | VisualMode::Generate | VisualMode::Recover
            ) {
                // The fixture reports no `target`, so the operation's own
                // label is the most specific name available. The assertion is
                // that *something* is named, not a particular string: the
                // defect was that the focal object was a description of a
                // drawing ("runtime-packets") rather than a name.
                assert!(
                    !snapshot.focal_object.is_empty()
                        && !snapshot.focal_object.ends_with("-packets"),
                    "{} must name the operation it is running, got {:?}",
                    mode.as_str(),
                    snapshot.focal_object
                );
            }
            assert_eq!(
                snapshot.progress.determinate,
                matches!(mode, VisualMode::Execute)
            );
        }
    }

    #[test]
    fn dagoal_transition_sequence_preserves_buddy_continuity_then_settles() {
        let transitions = [
            ("search", "read"),
            ("read", "code"),
            ("code", "test"),
            ("test", "failure"),
            ("failure", "recover"),
            ("verify", "success"),
            ("execute", "approval"),
            ("approval", "execute"),
        ];
        // A fresh target per transition.
        //
        // The sequence shares one `OiTarget` and so carries its motion state
        // from one pair to the next, which makes each pair's `before` the
        // *previous* pair's destination rather than its own origin. The
        // continuity assertion then compared a position from one scene against
        // a position from another and reported a jump that never happens on
        // screen: the real renderer eases 230 -> 284 -> 309 -> 316 across
        // this same transition.
        let mut phase = 0.0;
        for (from_name, to_name) in transitions {
            let target = disabled_oi_target();
            let from = semantic_fixture(from_name);
            let to = semantic_fixture(to_name);
            let from_mode = VisualMode::from_projection(&from);
            let to_mode = VisualMode::from_projection(&to);
            let before = {
                let (l, c) = composition_for(&from);
                target
                    .buddy_position(&from, from_mode, phase, true, &c, &l)
                    // `None` means the composition found no legal slot, which
                    // is a real answer rather than a failure: the content is
                    // what survives. The assertions below only describe frames
                    // where a character was actually placed.
                    .unwrap_or((0.0, 0.0))
            };
            let at_entry = {
                let (l, c) = composition_for(&to);
                target
                    .buddy_position(&to, to_mode, phase, true, &c, &l)
                    // `None` means the composition found no legal slot, which
                    // is a real answer rather than a failure: the content is
                    // what survives. The assertions below only describe frames
                    // where a character was actually placed.
                    .unwrap_or((0.0, 0.0))
            };
            let safe_right = scene_safe_area(to.attention_items.len()).unobscured_right;
            // The framebuffer's own destination, taken from the renderer rather
            // than restated. The old restatement clamped with the nominal
            // sprite width and ignored the scale the composition had chosen, so
            // it computed a position the renderer never used and then asserted
            // the motion settled there.
            let rendered_destination = {
                let (l, c) = composition_for(&to);
                target
                    .buddy_position(&to, to_mode, phase + 0.36, true, &c, &l)
                    // `None` means the composition found no legal slot, which
                    // is a real answer rather than a failure: the content is
                    // what survives. The assertions below only describe frames
                    // where a character was actually placed.
                    .unwrap_or((0.0, 0.0))
            };
            let old_safe_right = scene_safe_area(from.attention_items.len()).unobscured_right;
            let safe_area_changed = (old_safe_right - safe_right).abs() > 0.001;
            // `move_may_ease` owns the reflow rule; see motion.rs. A change of
            // scale is also a reflow: the composition shrinks the character to
            // yield to consequential content and restores it when the scene
            // clears, and the restore moves the character's clamp bounds.
            // A change of the operator's declared anchor is a command, not a
            // reflow: the character is being told to go somewhere else, so the
            // move is the point rather than a discontinuity to be smoothed over.
            //
            // The test's continuity rule was written before the fixture carried
            // anchors, so it treated every mode change as "the layout moved
            // under a settling character". With an anchor on either side, a
            // different destination is correct behaviour and easing is the
            // wrong answer to a direct instruction.
            let anchor_changed = from.buddy.as_ref().map(|b| b.anchor.as_str())
                != to.buddy.as_ref().map(|b| b.anchor.as_str());
            let forced = anchor_changed
                || !move_may_ease(before, &to, safe_right)
                || super::motion::scale_changed(&from, &to, safe_right);
            // A frame with no legal slot has no position to be continuous
            // *from*, so the continuity assertion is vacuous rather than
            // violated. That is the honest reading: a character that was not
            // drawn cannot have jumped.
            let placed = || at_entry != (0.0, 0.0);
            let motion_start = if safe_area_changed || forced || !placed() {
                at_entry
            } else {
                assert!(
                    (before.0 - at_entry.0).abs() < 0.001,
                    "{from_name}->{to_name} jumped: before={before:?} entry={at_entry:?}"
                );
                before
            };
            let midpoint = {
                let (l, c) = composition_for(&to);
                target
                    .buddy_position(&to, to_mode, phase + 0.18, true, &c, &l)
                    // `None` means the composition found no legal slot, which
                    // is a real answer rather than a failure: the content is
                    // what survives. The assertions below only describe frames
                    // where a character was actually placed.
                    .unwrap_or((0.0, 0.0))
            };
            if (rendered_destination.0 - motion_start.0).abs() > 4.0 {
                assert!(
                    midpoint.0 > motion_start.0.min(rendered_destination.0)
                        && midpoint.0 < motion_start.0.max(rendered_destination.0),
                    "{from_name}->{to_name} did not ease horizontally: before={before:?} midpoint={midpoint:?} destination={rendered_destination:?} phase={phase}"
                );
            } else if (rendered_destination.1 - motion_start.1).abs() > 4.0 {
                assert!(
                    midpoint.1 > motion_start.1.min(rendered_destination.1)
                        && midpoint.1 < motion_start.1.max(rendered_destination.1),
                    "{from_name}->{to_name} did not ease vertically: before={before:?} midpoint={midpoint:?} destination={rendered_destination:?} phase={phase}"
                );
            }
            let settled = {
                let (l, c) = composition_for(&to);
                target
                    .buddy_position(&to, to_mode, phase + 0.36, true, &c, &l)
                    // `None` means the composition found no legal slot, which
                    // is a real answer rather than a failure: the content is
                    // what survives. The assertions below only describe frames
                    // where a character was actually placed.
                    .unwrap_or((0.0, 0.0))
            };
            assert!(
                (settled.0 - rendered_destination.0).abs() < 0.001,
                "{to_name} did not settle: settled={settled:?} destination={rendered_destination:?} phase={phase}"
            );
            phase += 1.0;
        }
    }

    #[test]
    fn reduced_motion_snaps_buddy_without_bob_or_intermediate_motion() {
        let target = disabled_oi_target();
        let search = semantic_fixture("search");
        let read = semantic_fixture("read");
        let search_mode = VisualMode::from_projection(&search);
        let read_mode = VisualMode::from_projection(&read);
        let _ = {
            let (l, c) = composition_for(&search);
            target
                .buddy_position(&search, search_mode, 0.0, true, &c, &l)
                // `None` means the composition found no legal slot, which
                // is a real answer rather than a failure: the content is
                // what survives. The assertions below only describe frames
                // where a character was actually placed.
                .unwrap_or((0.0, 0.0))
        };
        let actual = {
            let (l, c) = composition_for(&read);
            target
                .buddy_position(&read, read_mode, 10.0, false, &c, &l)
                // `None` means the composition found no legal slot, which
                // is a real answer rather than a failure: the content is
                // what survives. The assertions below only describe frames
                // where a character was actually placed.
                .unwrap_or((0.0, 0.0))
        };
        let (read_layout, read_composition) = composition_for(&read);
        let expected = buddy_target(&read, read_mode, &read_layout, &read_composition);
        // `actual` is the *drawn* position and is always a tuple here: the
        // fixture is known to be placeable. `expected` is the composed target,
        // and the two must agree, or the clamp moved the character somewhere
        // the composition never checked.
        let Some(expected) = expected else {
            panic!("the fixture must have a legal slot: the drawn position is {actual:?}");
        };
        assert_eq!(actual, (expected.0.round(), expected.1.round()));
    }

    #[test]
    fn enlarged_buddy_chooses_an_open_lane_for_projected_nodes() {
        let projection = Projection {
            entities: vec![
                ProjectionEntity {
                    id: "root".to_owned(),
                    kind: "task".to_owned(),
                    ..ProjectionEntity::default()
                },
                ProjectionEntity {
                    id: "child".to_owned(),
                    ..ProjectionEntity::default()
                },
            ],
            ..Projection::default()
        };
        let (frame_layout, frame_composition) = composition_for(&projection);
        let target = buddy_target(
            &projection,
            VisualMode::Search,
            &frame_layout,
            &frame_composition,
        );
        let Some(target) = target else {
            panic!("the fixture must place the character");
        };
        assert_ne!(target, (112.0, 105.0));
        assert!(buddy_anchor_is_clear(target, &frame_composition));
    }

    #[test]
    fn approval_hit_map_uses_canonical_ids_scopes_and_physical_transform() {
        let projection = Projection {
            attention_items: vec![ProjectionAttention {
                id: "approval:apr_1".to_owned(),
                approval_id: "apr_1".to_owned(),
                requires_action: true,
                scopes: vec!["call".to_owned(), "task".to_owned()],
                ..ProjectionAttention::default()
            }],
            ..Projection::default()
        };
        let map = attention_hit_map(&projection);
        let oi_inner = PixelRect {
            x: 100.0,
            y: 50.0,
            width: 768.0,
            height: 512.0,
        };
        let physical = |logical_x: f32, logical_y: f32| {
            (
                oi_inner.x + logical_x / SCENE_WIDTH * oi_inner.width,
                oi_inner.y + logical_y / SCENE_HEIGHT * oi_inner.height,
            )
        };

        // The click targets are derived from the buttons the rail actually
        // drew, not from hardcoded scene coordinates. The coordinates were
        // written when every scope was given an equal share of the row; the
        // controls now have a minimum width so their labels fit, which moved
        // them - and a hit test aimed at a stale coordinate tests nothing but
        // its own staleness.
        let rail = scene_safe_area(1)
            .attention_rail
            .expect("an approval reserves a rail");
        let buttons = super::attention::attention_button_rects(
            &projection.attention_items[0],
            rail.x + 10.0,
            rail.y + 12.0 + 36.0,
            rail.right() - 10.0,
        );
        let centre = |index: usize| {
            let (rect, label, _) = &buttons[index];
            (
                (rect.x + rect.width * 0.5, rect.y + rect.height * 0.5),
                *label,
            )
        };
        let ((cx, cy), _) = centre(0);
        let (x, y) = physical(cx, cy);
        assert_eq!(
            map.hit_physical(x, y, oi_inner),
            Some(&AttentionAction::Approve {
                approval_id: "apr_1".to_owned(),
                scope: "call".to_owned(),
            })
        );
        let ((cx, cy), _) = centre(1);
        let (x, y) = physical(cx, cy);
        assert_eq!(
            map.hit_physical(x, y, oi_inner),
            Some(&AttentionAction::Approve {
                approval_id: "apr_1".to_owned(),
                scope: "task".to_owned(),
            })
        );
        // DENY is the last control, and it is derived the same way - the
        // position of the button the rail actually drew.
        let deny_index = buttons
            .iter()
            .position(|(_, label, _)| *label == "DENY")
            .expect("DENY must always be present");
        let ((cx, cy), _) = centre(deny_index);
        let (x, y) = physical(cx, cy);
        assert_eq!(
            map.hit_physical(x, y, oi_inner),
            Some(&AttentionAction::Deny {
                approval_id: "apr_1".to_owned(),
            })
        );
        assert!(map.hit_physical(oi_inner.x, oi_inner.y, oi_inner).is_none());
    }

    #[test]
    fn approval_hit_map_rejects_display_only_authority_identity() {
        let projection = Projection {
            attention_items: vec![ProjectionAttention {
                id: "approval:display-only-id".to_owned(),
                requires_action: true,
                ..ProjectionAttention::default()
            }],
            ..Projection::default()
        };
        let map = attention_hit_map(&projection);
        let oi_inner = PixelRect {
            x: 0.0,
            y: 0.0,
            width: 384.0,
            height: 256.0,
        };
        assert!(map.hit_physical(278.0, 67.0, oi_inner).is_none());
    }

    /// The states the golden set must cover.
    const GOLDEN_STATES: [&str; 13] = [
        "idle", "thinking", "search", "inspect", "read", "code", "execute", "test", "verify",
        "approval", "failure", "recover", "success",
    ];

    /// Write the goldens from the current renderer.
    ///
    /// `ATHENA_UPDATE_OI_GOLDENS=1 cargo test` regenerates the file. The point
    /// is that the golden is *derived* from the renderer rather than written by
    /// hand: a hand-written table describing what a scene ought to show is what
    /// let `code-diff` pass against a scene that drew a tree and a caret.
    /// Regenerating is a deliberate act, and the review of the diff shows what
    /// actually changed on screen.
    #[test]
    fn regenerate_semantic_scene_goldens_when_asked() {
        if std::env::var("ATHENA_UPDATE_OI_GOLDENS").as_deref() != Ok("1") {
            return;
        }
        let mut goldens: BTreeMap<String, SemanticSceneSnapshot> = BTreeMap::new();
        for name in GOLDEN_STATES {
            goldens.insert(
                name.to_owned(),
                semantic_scene_snapshot(&semantic_fixture(name)),
            );
        }
        let path = std::path::Path::new(env!("CARGO_MANIFEST_DIR"))
            .join("assets/oi/semantic-scene-goldens.json");
        let mut rendered = serde_json::to_string_pretty(&goldens).expect("goldens serialize");
        rendered.push('\n');
        std::fs::write(&path, rendered).expect("goldens write");
    }

    #[test]
    fn dagoal_semantic_scene_goldens_cover_all_required_states() {
        let goldens: BTreeMap<String, SemanticSceneSnapshot> = serde_json::from_str(include_str!(
            "../../../assets/oi/semantic-scene-goldens.json"
        ))
        .expect("semantic scene goldens should be valid JSON");
        let required = GOLDEN_STATES;
        assert_eq!(goldens.len(), required.len());
        for name in required {
            let projection = semantic_fixture(name);
            let expected = goldens
                .get(name)
                .unwrap_or_else(|| panic!("missing semantic golden {name}"));
            let actual = semantic_scene_snapshot(&projection);
            assert_eq!(&actual, expected, "semantic scene mismatch for {name}");
            // One composition for both the placement and the legality check.
            // Composing twice could produce a position that was legal against
            // one frame and drawn against another.
            let (frame_layout, frame_composition) = composition_for(&projection);
            // The character is either placed legally or not placed at all.
            // `NoRoom` is a real answer, not a failure: the content is what
            // survives, and a frame whose artifact fills the stage leaves
            // nowhere legal to stand. The contract is that no *placed*
            // character overlaps content.
            //
            // It used to be that the character was always placed and never
            // overlapped, which was only true because the content the
            // character could overlap was not reserved - the Code source
            // viewport, the check list and the Read document were all drawn
            // into a region composition knew nothing about.
            let target = super::motion::resolve_buddy_target(
                &projection,
                VisualMode::from_projection(&projection),
                &frame_layout,
                &frame_composition,
            );
            if frame_composition.placement.centre().is_some() {
                assert!(
                    target.legal,
                    "Buddy was placed illegally in {name} at {:?}",
                    target.position
                );
                assert!(
                    buddy_anchor_is_clear(target.position, &frame_composition),
                    "Buddy overlaps a semantic node in {name} at {:?}",
                    target.position
                );
            }
        }
    }

    #[test]
    fn failure_scene_keeps_localized_failure_and_unrelated_success_without_progress() {
        let snapshot = semantic_scene_snapshot(&semantic_fixture("failure"));
        assert_eq!(snapshot.failed_entity_ids, vec!["failed-call"]);
        assert_eq!(snapshot.successful_entity_ids, vec!["unrelated-success"]);
        assert_eq!(
            snapshot.failure_diagnostic_locations,
            vec!["src/main.rs:42"]
        );
        assert!(!snapshot.progress.determinate);
        assert_eq!(snapshot.progress.value_percent, None);
    }

    #[test]
    fn verification_scene_projects_the_same_gate_statuses_as_the_evidence() {
        let snapshot = semantic_scene_snapshot(&semantic_fixture("verify"));
        // The focal object is the check list, by the projection's own names.
        // This could not be asserted before: the scene drew five anonymous
        // circles, so no check name was ever on screen and the previous
        // assertion had to settle for the string "verification-gate" - which
        // described a drawing rather than anything the operator could read.
        assert_eq!(
            snapshot.focal_object, "unit,release",
            "the verify scene's focal object must be the named checks"
        );
        assert_eq!(snapshot.verification_status, "PASSED");
        assert_eq!(
            snapshot.verification_check_statuses,
            vec!["passed", "passed"]
        );
        assert_eq!(snapshot.buddy_state, "VERIFYING");
    }
}
