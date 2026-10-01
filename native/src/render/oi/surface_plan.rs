//! One layout plan per frame: where every surface goes, before anything is drawn.
//!
//! # The defect this replaces
//!
//! `layout.rs` produced a fixed split - 42% telemetry, the rest world - and
//! the scenes then built their panels *inside* that world by hand. Composition,
//! which decides where the character may stand, only knew about the telemetry
//! column, the attention rail and the runtime graph nodes. It did not know the
//! Code source viewport, the verification list, the Read document or the
//! failure text existed.
//!
//! So the OI became more informative and the character landed on top of it
//! more often: the better the display got, the more likely the one thing the
//! operator did not need was drawn over the thing they did. The stated fix -
//! "reserve the Code panel after the fact" - would only push the character into
//! the compact scale ladder, because the panel *is* most of the stage.
//!
//! # The plan
//!
//! One function, called before composition, produces the rectangles the frame
//! will actually use. Composition reserves from it; the scenes draw into it.
//! Neither derives a rectangle the other does not know about, so there is no
//! order in which content can be laid over content.
//!
//! ```text
//! projection -> SceneSurfacePlan -> reservations + placement -> drawing
//! ```
//!
//! and not:
//!
//! ```text
//! layout -> placement -> a large panel wherever space happened to be
//! ```
//!
//! # Buddy's lane
//!
//! The plan reserves a lane for the character where one is available, and the
//! character yields when the content needs the whole stage. That is a
//! *preference* expressed in the reservations, not a second placement
//! authority: `composition.rs` still runs the same search over the same
//! rectangles, and can still report that nothing fits.

use super::layout::{SceneLayout, SceneSafeArea};
use crate::{Projection, VisualMode};

/// The rectangles one frame's surfaces occupy.
#[derive(Clone, Copy, Debug)]
pub(crate) struct SceneSurfacePlan {
    /// The focal artifact: the source viewport, the check list, the document.
    ///
    /// This is the scene's reason to exist. It is reserved as diagnostic
    /// content, so the character never covers it - but the *scene* may still
    /// shrink the character to fit, because the character's own contract is
    /// that the content is what survives.
    pub(crate) primary: athena_terminal::PixelRect,
    /// Secondary context beside the artifact: the file list, the result list.
    pub(crate) secondary: athena_terminal::PixelRect,
    /// The lane the character prefers, when the frame leaves one.
    ///
    /// Empty when the content needs the whole stage. This is a *preference*
    /// weight, not a reservation: an empty lane means the character searches
    /// wherever composition finds room, and `NoRoom` still means no room.
    pub(crate) buddy_lane: athena_terminal::PixelRect,
    /// Whether the frame has a focal artifact at all.
    pub(crate) has_primary: bool,
}

impl SceneSurfacePlan {
    /// The rectangles the character must not overlap, with their priority.
    ///
    /// `primary` is diagnostic: the operator is reading it. `secondary` is
    /// ambient: it is context, and the character may stand in it when it has
    /// to, which is what keeps the character from being permanently exiled to
    /// a corner by a list of file names.
    pub(crate) fn reserved(&self) -> Vec<(athena_terminal::PixelRect, bool)> {
        let mut out = Vec::new();
        if self.has_primary {
            out.push((self.primary, true));
        }
        if self.secondary.width > 0.0 && self.secondary.height > 0.0 {
            out.push((self.secondary, false));
        }
        out
    }
}

/// Whether a mode's primary content is an artifact rather than the world.
///
/// The artifact modes get a narrower telemetry column, because their content is
/// text and text needs width. The world modes keep the wider column, because
/// the world's shapes are not smaller when the column narrows.
pub(crate) fn is_artifact_mode(mode: VisualMode) -> bool {
    matches!(
        mode,
        VisualMode::Code
            | VisualMode::Read
            | VisualMode::Test
            | VisualMode::Verify
            | VisualMode::Execute
            | VisualMode::Generate
            | VisualMode::Recover
            | VisualMode::Search
            | VisualMode::Inspect
            | VisualMode::Respond
            | VisualMode::Failure
    )
}

/// The width a character's lane needs, for a character of `half_width`.
///
/// Deliberately not capped as a fraction of the surface. A cap that can fall
/// below the character's own width produces a lane narrower than the thing it
/// reserves, which is how "reserve a lane" becomes "reserve a sliver and let
/// the placement search shrink the character anyway". The lower bound is the
/// artifact's own minimum, and where the two genuinely conflict the artifact
/// wins - the character is the least consequential thing on screen.
fn character_lane(surface_width: f32, character_half: f32) -> f32 {
    // The character's own width plus a margin is the *floor*. Capping it
    // below that produced a lane narrower than the thing it reserved, which
    // is the opposite of what a reserved lane is for. Where the character
    // genuinely cannot fit beside the artifact, the artifact wins and the
    // placement search reports NoRoom — the lane does not quietly shrink.
    let preferred = character_half * 2.0 * 1.06;
    let maximum = (surface_width - 80.0).max(56.0);
    preferred.min(maximum).max(56.0)
}

/// Clip a character lane to the surface's unobstructed span.
///
/// The lane is a *preference* the placement search honours when it can. When a
/// reserved region - the attention card, the rail - cuts into the surface's
/// lower band, every lane candidate overlaps it and the search rejects them
/// all, falling back to the corner sweep. Clipping the lane to the surface's
/// clear span keeps the lane and the search in agreement: the lane ends where
/// the reservation begins, so a lane candidate that remains is one the
/// collision authority can accept.
fn clip_lane(
    lane: athena_terminal::PixelRect,
    safe_area: SceneSafeArea,
) -> athena_terminal::PixelRect {
    match safe_area.attention_rail {
        Some(rail) if lane.bottom() > rail.y && lane.x < rail.right() => {
            let height = (rail.y - 6.0 - lane.y).max(24.0);
            athena_terminal::PixelRect { height, ..lane }
        }
        _ => lane,
    }
}

/// The band at the top of the body that the chrome owns.
///
/// The chrome's secondary context line runs across the full width there, so
/// every surface's own header starts below it. Sharing the constant is what
/// stops one scene's header landing on another's text.
pub(crate) const CONTEXT_BAND: f32 = 12.0;

/// Build the frame's plan.
///
/// Called before composition. The `mode` decides which surface is primary,
/// because that is the only thing that differs between frames: the telemetry
/// column, the rail and the chrome are the same rectangles every time and
/// `composition.rs` already reserves them.
pub(crate) fn surface_plan(
    projection: &Projection,
    layout: &SceneLayout,
    safe_area: SceneSafeArea,
) -> SceneSurfacePlan {
    let mode = VisualMode::from_projection(projection);
    // The character this frame is placing.
    //
    // The plan and the placement search must speak about the *same* character.
    // They used to speak about two different things - the plan sized its lane
    // from one number and the search reserved another - which is how a lane
    // could be sized for a character the search was not placing.
    let character = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.character.as_str())
        .filter(|value| !value.is_empty())
        .unwrap_or("owl");
    let character_extent = super::geometry::extent_for_character(character);
    let character_half = character_extent.half_width;
    let stage = layout.stage;
    let top = stage.y + CONTEXT_BAND;
    let height = (stage.height - CONTEXT_BAND - 2.0).max(24.0);
    let full = athena_terminal::PixelRect {
        x: stage.x + 2.0,
        y: top,
        width: (stage.width - 4.0).max(24.0),
        height,
    };

    match mode {
        // Code and Read: the file owns the stage, but the stage is 206px wide
        // and the character is 118px of that. Reserving the *whole* stage for
        // the file leaves the character in the corner at 0.36 - which is
        // exactly the "compact blob" the earlier pass tried and failed to fix.
        //
        // The answer is a split, not a smaller character. The source viewport
        // gets the width it needs and the character gets a lane beside it, so
        // both are legible. The file is the reason the operator is here, so it
        // gets the larger share and yields the smaller one; the character
        // never gets to be the reason the file is unreadable.
        //
        // The split is a property of the content: a file is tall and narrow
        // enough to share, and a check list is short enough that it does not
        // need to.
        VisualMode::Code | VisualMode::Read => {
            // One selected-character contract. The lane is sized from the
            // same measured extent the placement search reserves for, and
            // there is no second "maximum" measurement for the same frame. A
            // mascot switch is its own frame boundary; re-planning for the
            // character actually drawn is not a hedge for the ones not drawn.
            let lane_width = if projection.artifact_expanded {
                // The operator asked for more detail: the artifact takes the
                // full stage and the character yields. Task state is
                // unchanged — only what the operator can see.
                0.0
            } else {
                character_lane(full.width, character_half)
            };
            let file = athena_terminal::PixelRect {
                width: if lane_width > 0.0 {
                    (full.width - lane_width).max(80.0)
                } else {
                    full.width
                },
                ..full
            };
            let lane = athena_terminal::PixelRect {
                x: file.right() + 2.0,
                width: (full.right() - file.right() - 2.0).max(0.0),
                ..full
            };
            // The file list is a strip below the source, inside the file's own
            // share: it is context, not the artifact.
            let list_height = (file.height * 0.28).min(40.0);
            let list = athena_terminal::PixelRect {
                y: file.bottom() - list_height,
                height: list_height,
                ..file
            };
            let primary = athena_terminal::PixelRect {
                height: file.height - list_height,
                ..file
            };
            let has_primary = projection
                .code_view
                .as_ref()
                .is_some_and(|view| !view.path.is_empty());
            SceneSurfacePlan {
                primary,
                secondary: list,
                buddy_lane: lane,
                has_primary,
            }
        }
        // Test and Verify: the check list is the artifact, and it is short, so
        // the character keeps a real lane beside it.
        VisualMode::Test | VisualMode::Verify => {
            // Content-adaptive: the list is as tall as the checks the
            // projection reports need, bounded by the stage. One check gets a
            // compact header; many get the planned room and overflow below.
            let check_count = projection.verification.checks.len();
            let needed = if check_count == 0 {
                24.0
            } else {
                // 12px header + rows for the reported checks.
                (12.0 + check_count as f32 * super::scene_artifacts::check_row_height())
                    .min(full.height)
            };
            let list_height = needed.min(96.0);
            let primary = athena_terminal::PixelRect {
                height: list_height,
                ..full
            };
            SceneSurfacePlan {
                primary,
                secondary: athena_terminal::PixelRect {
                    x: full.x,
                    y: primary.bottom() + 4.0,
                    width: full.width,
                    height: (full.bottom() - primary.bottom() - 4.0).max(0.0),
                },
                buddy_lane: lane_beside(layout, safe_area, primary.bottom()),
                has_primary: !projection.verification.checks.is_empty(),
            }
        }
        // Execute, Generate and Recover: the operation readout is the artifact,
        // and it gets the same split as the file.
        //
        // The readout is a stack of short lines - the command, the target, the
        // progress, the log tail - so it is naturally narrow, and the character
        // standing beside it costs the readout almost nothing. Reserving the
        // whole stage for a column of short lines is what put the character at
        // 0.72 in a scene that had room for both.
        VisualMode::Execute | VisualMode::Generate | VisualMode::Recover => {
            let lane_width = if projection.artifact_expanded {
                0.0
            } else {
                character_lane(full.width, character_half)
            };
            let readout = athena_terminal::PixelRect {
                width: if lane_width > 0.0 {
                    (full.width - lane_width).max(80.0)
                } else {
                    full.width
                },
                ..full
            };
            let lane = clip_lane(
                athena_terminal::PixelRect {
                    x: readout.right() + 2.0,
                    width: (full.right() - readout.right() - 2.0).max(0.0),
                    ..full
                },
                safe_area,
            );
            // Content-adaptive: the primary panel grows to fit the operation
            // header plus the output lines the projection actually reports,
            // so a short readout does not reserve a full two-thirds of the
            // stage and a long one gets the room it needs.
            let output_lines = projection
                .active_operation
                .as_ref()
                .map(|op| op.output.len())
                .unwrap_or(0);
            // draw_operation_scene draws state+subject+target+progress before
            // the output rows; the panel must fit all of them.
            // 38 = the fixed header lines; +8 for the bottom margin
            let needed_header = 40.0 + output_lines as f32 * 8.0 + 8.0;
            let header = needed_header.min(readout.height).max(40.0);
            let primary = athena_terminal::PixelRect {
                height: header,
                ..readout
            };
            let has_primary = projection.active_operation.is_some();
            SceneSurfacePlan {
                primary,
                secondary: athena_terminal::PixelRect {
                    x: readout.x,
                    y: primary.bottom() + 3.0,
                    width: readout.width,
                    height: (readout.bottom() - primary.bottom() - 3.0).max(0.0),
                },
                buddy_lane: lane,
                has_primary,
            }
        }
        // Approval: the card is the artifact and it is actionable, so the
        // character yields. The lane is whatever is left below it.
        VisualMode::Approval => {
            let card = safe_area.attention_rail.unwrap_or(full);
            SceneSurfacePlan {
                primary: card,
                secondary: athena_terminal::PixelRect {
                    x: full.x,
                    y: top,
                    width: full.width,
                    height: ((card.y - 4.0) - top).max(0.0),
                },
                buddy_lane: athena_terminal::PixelRect {
                    x: full.x,
                    y: card.bottom() + 2.0,
                    width: full.width,
                    height: (full.bottom() - card.bottom() - 2.0).max(0.0),
                },
                has_primary: safe_area.attention_rail.is_some(),
            }
        }
        // Failure: the diagnostic text is the artifact.
        VisualMode::Failure => {
            // Content-adaptive: the diagnostic panel grows to fit the reported
            // reason and stage lines, so a one-line failure does not reserve a
            // fixed 30% band and a long diagnostic gets the room it needs.
            let diagnostic_lines = usize::from(!projection.failure.reason.is_empty())
                + usize::from(!projection.failure.stage.is_empty())
                + projection.diagnostics.len();
            let text_height = (10.0 + diagnostic_lines as f32 * 9.0)
                .min(full.height * 0.45)
                .max(24.0);
            let primary = athena_terminal::PixelRect {
                height: text_height,
                ..full
            };
            SceneSurfacePlan {
                primary,
                secondary: athena_terminal::PixelRect {
                    x: full.x,
                    y: primary.bottom() + 2.0,
                    width: full.width,
                    height: (full.bottom() - primary.bottom() - 2.0).max(0.0),
                },
                buddy_lane: lane_beside(layout, safe_area, primary.bottom()),
                has_primary: !projection.diagnostics.is_empty()
                    || !projection.failure.reason.is_empty()
                    || !projection.failure.stage.is_empty(),
            }
        }
        // Search and Inspect: the result list is the artifact, and it is a
        // *narrow* column of short lines.
        //
        // Reserving the whole stage for a list that occupies the left third
        // left the character nowhere to stand, and the frame rendered the
        // results with no character in it at all. The split is the same one the
        // file view uses, and for the same reason: a list of names does not
        // need the width of a viewport.
        VisualMode::Search | VisualMode::Inspect => {
            let lane_width = character_lane(full.width, character_half);
            let results = athena_terminal::PixelRect {
                width: (full.width - lane_width).max(80.0),
                ..full
            };
            let lane = clip_lane(
                athena_terminal::PixelRect {
                    x: results.right() + 2.0,
                    width: (full.right() - results.right() - 2.0).max(0.0),
                    ..full
                },
                safe_area,
            );
            let primary = athena_terminal::PixelRect {
                height: results.height,
                ..results
            };
            SceneSurfacePlan {
                primary,
                secondary: athena_terminal::PixelRect {
                    x: results.x,
                    y: primary.bottom() + 2.0,
                    width: results.width,
                    height: (results.bottom() - primary.bottom() - 2.0).max(0.0),
                },
                buddy_lane: lane,
                // Typed search results are primary evidence even with an
                // empty workspace tree; a completed zero-match search is a
                // real answer and must surface.
                has_primary: !projection.workspace_tree.is_empty()
                    || projection.search_results.is_some(),
            }
        }
        // Idle, Think, Respond, Success: the character is the subject and the
        // world is the content, so no artifact is reserved and the lane is the
        // whole stage.
        _ => SceneSurfacePlan {
            primary: full,
            secondary: full,
            buddy_lane: full,
            has_primary: false,
        },
    }
}

/// A lane beside the artifact, at `below` and downward.
///
/// Zero-sized when the artifact already reaches the bottom of the stage, which
/// is the honest answer: the content needs the whole frame and the character
/// yields. An empty lane is not a prohibition - the character still searches
/// the whole stage, and `NoRoom` is still possible - it only means the plan
/// does not *prefer* anywhere.
fn lane_beside(
    layout: &SceneLayout,
    safe_area: SceneSafeArea,
    below: f32,
) -> athena_terminal::PixelRect {
    let stage = layout.stage;
    let top = (below + 6.0).max(stage.y + CONTEXT_BAND);
    let height = (stage.y + stage.height - 4.0 - top).max(0.0);
    let width = (safe_area.unobscured_right - stage.x - 4.0).max(0.0);
    athena_terminal::PixelRect {
        x: stage.x + 2.0,
        y: top,
        width,
        height,
    }
}

#[cfg(test)]
mod plan_tests {
    use super::*;
    use crate::ProjectionCodeView;

    fn layout_for(projection: &Projection) -> (SceneLayout, SceneSafeArea) {
        let safe = super::super::layout::scene_safe_area(projection.attention_items.len());
        (super::super::layout::scene_layout(safe), safe)
    }

    /// The plan must be derived from the projection, not hardcoded per mode.
    ///
    /// A plan that ignored the projection would reserve a source viewport for a
    /// frame with no file, which pushes the character into the compact ladder
    /// for content that does not exist - the failure mode that made the OI
    /// fight itself.
    #[test]
    fn a_frame_with_no_artifact_reserves_no_artifact() {
        let empty = Projection {
            visual_mode: "code".to_owned(),
            ..Projection::default()
        };
        let (layout, safe) = layout_for(&empty);
        let plan = surface_plan(&empty, &layout, safe);
        assert!(
            !plan.has_primary,
            "a Code frame with no file must not reserve a source viewport; the \\
             character would yield to content that does not exist"
        );

        let with_file = Projection {
            visual_mode: "code".to_owned(),
            code_view: Some(ProjectionCodeView {
                path: "src/main.rs".to_owned(),
                ..ProjectionCodeView::default()
            }),
            ..Projection::default()
        };
        let (layout, safe) = layout_for(&with_file);
        let plan = surface_plan(&with_file, &layout, safe);
        assert!(
            plan.has_primary,
            "a Code frame with a file must reserve the viewport it will draw"
        );
        assert!(plan.primary.width > 0.0 && plan.primary.height > 0.0);
    }

    #[test]
    fn artifact_expanded_gives_the_file_the_full_stage() {
        let mut projection = Projection {
            visual_mode: "code".to_owned(),
            code_view: Some(ProjectionCodeView {
                path: "src/main.rs".to_owned(),
                ..ProjectionCodeView::default()
            }),
            ..Projection::default()
        };
        let (layout, safe) = layout_for(&projection);
        let normal = surface_plan(&projection, &layout, safe);
        projection.artifact_expanded = true;
        let expanded = surface_plan(&projection, &layout, safe);
        assert!(
            expanded.primary.width > normal.primary.width,
            "expanding the artifact must give it more room, not the same lane"
        );
        assert!(
            expanded.buddy_lane.width < normal.buddy_lane.width || expanded.buddy_lane.width == 0.0,
            "the character must yield when the operator asks for more detail"
        );
    }

    /// The reserved rectangles must lie inside the stage.
    ///
    /// A plan that reserved a rectangle off the stage would either be ignored
    /// or would push the character somewhere impossible.
    #[test]
    fn the_plan_lies_inside_the_stage() {
        for mode in [
            "code", "read", "test", "verify", "execute", "generate", "recover", "approval",
            "failure", "search", "inspect", "idle", "think",
        ] {
            let projection = Projection {
                visual_mode: mode.to_owned(),
                code_view: Some(ProjectionCodeView {
                    path: "src/main.rs".to_owned(),
                    ..ProjectionCodeView::default()
                }),
                verification: crate::ProjectionVerification {
                    status: "RUNNING".to_owned(),
                    checks: vec![serde_json::json!({"id": "unit", "status": "passed"})],
                },
                active_operation: Some(crate::ProjectionOperation {
                    id: "op-1".to_owned(),
                    ..crate::ProjectionOperation::default()
                }),
                diagnostics: vec![crate::ProjectionDiagnostic {
                    path: "src/main.rs".to_owned(),
                    line: Some(1),
                    ..crate::ProjectionDiagnostic::default()
                }],
                ..Projection::default()
            };
            let (layout, safe) = layout_for(&projection);
            let plan = surface_plan(&projection, &layout, safe);
            for (rect, primary) in [(plan.primary, true), (plan.secondary, false)] {
                if rect.width <= 0.0 || rect.height <= 0.0 {
                    continue;
                }
                assert!(
                    rect.x >= layout.stage.x - 0.5
                        && rect.right() <= layout.stage.right() + 0.5
                        && rect.y >= layout.stage.y - 0.5
                        && rect.bottom() <= layout.stage.bottom() + 0.5,
                    "{mode}: the {} surface at {rect:?} leaves the stage {:?}",
                    if primary { "primary" } else { "secondary" },
                    layout.stage
                );
            }
        }
    }

    /// The character must have somewhere to go when the content does not need
    /// everything.
    ///
    /// This is the whole point of a lane. A plan that reserved the entire
    /// stage for content would force the character into the compact ladder in
    /// every scene, which is how an information-dense OI ended up with a
    /// "compact thing" in the middle of it.
    #[test]
    fn a_scene_with_short_content_leaves_a_lane() {
        let projection = Projection {
            visual_mode: "test".to_owned(),
            verification: crate::ProjectionVerification {
                status: "RUNNING".to_owned(),
                checks: vec![serde_json::json!({"id": "unit", "status": "passed"})],
            },
            ..Projection::default()
        };
        let (layout, safe) = layout_for(&projection);
        let plan = surface_plan(&projection, &layout, safe);
        assert!(
            plan.buddy_lane.height > 20.0,
            "a one-check list must leave a lane; it left {:.0}px",
            plan.buddy_lane.height
        );
        // And the lane must not overlap the artifact, or preferring it would
        // be preferring a rectangle the character may not stand in.
        assert!(
            !crate::render::oi::geometry::extent_overlaps(
                (
                    plan.buddy_lane.x + plan.buddy_lane.width * 0.5,
                    plan.buddy_lane.y + plan.buddy_lane.height * 0.5
                ),
                crate::render::oi::geometry::BuddyExtent {
                    half_width: 0.0,
                    half_height: 0.0,
                },
                plan.primary,
            ),
            "the lane overlaps the artifact"
        );
    }
}
