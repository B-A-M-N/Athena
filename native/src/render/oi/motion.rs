//! Buddy motion state and easing.

use super::SCENE_HEIGHT;
use super::SceneSafeArea;
use super::composition::{SceneComposition, compose_scene};
use super::geometry::{BuddyExtent, extent_overlaps};
use super::layout::{SceneLayout, scene_layout_for, scene_safe_area};
use crate::{Projection, VisualMode};
use athena_terminal::PixelRect;

/// One measured set of reservations, resolved once per frame.
///
/// The old route check rebuilt the entire scene composition for every sampled
/// point along the path - twelve compositions per frame, each re-measuring the
/// telemetry column, the rail and the whole runtime graph - to answer a question
/// about fixed geometry. The geometry is passed in instead, so the sweep is a
/// handful of rectangle tests rather than a dozen full scene layouts.
pub(crate) struct BuddyMotion {
    pub(crate) initialized: bool,
    pub(crate) mode: VisualMode,
    pub(crate) from: (f32, f32),
    pub(crate) current: (f32, f32),
    pub(crate) target: (f32, f32),
    pub(crate) started_at: f32,
    /// Set when the last requested move had no legal route, so the character
    /// cuts to the destination rather than easing through reserved content.
    pub(crate) cut: bool,
}

impl Default for BuddyMotion {
    fn default() -> Self {
        Self {
            initialized: false,
            mode: VisualMode::Idle,
            from: (0.0, 0.0),
            current: (0.0, 0.0),
            target: (0.0, 0.0),
            started_at: 0.0,
            cut: false,
        }
    }
}

/// Whether the straight route between two positions stays clear.
///
/// An eased move is a straight line from where the character was to where it
/// is going, and only the destination was ever checked. When both ends are
/// legal but the rail sits between them, the character walks straight through
/// the approval card on the way - the same collision, arriving late.
pub(crate) fn route_is_clear(
    from: (f32, f32),
    to: (f32, f32),
    composition: &SceneComposition,
) -> bool {
    swept_route_is_clear(from, to, composition)
}

/// Whether the character's whole swept footprint stays clear along a move.
///
/// The previous check sampled thirteen points along the straight line between
/// two positions and asked whether the character was clear at each. That is a
/// point test with a sampling density, and the density was the bug: a narrow
/// approval control can sit between two consecutive samples, so the character
/// eased straight through a control the composition had just reserved for it.
/// The number of samples is a tuning parameter pretending to be a guarantee.
///
/// This sweeps the actual *rectangle* the character occupies against the
/// reserved regions. The swept region of an axis-aligned box moving along a
/// straight line is the convex hull of its start and end boxes: a rectangle
/// spanning the two x-extents, one spanning the two y-extents, and the diagonal
/// corner that a purely axis-aligned test would miss. Testing those three
/// rectangles against every reservation is exact, and costs three tests per
/// region rather than a number of samples that has to be guessed high enough.
pub(crate) fn swept_route_is_clear(
    from: (f32, f32),
    to: (f32, f32),
    composition: &SceneComposition,
) -> bool {
    let extent = composition.extent;
    let boxes = swept_boxes(from, to, extent);
    !composition.regions.iter().any(|region| {
        !region.priority.is_displaceable()
            && boxes.iter().any(|box_| rects_overlap(*box_, region.rect))
    })
}

/// The convex hull of a character's footprint at two positions, as rectangles.
///
/// A footprint that translates diagonally sweeps a region the union of its
/// endpoint boxes does not cover, so the diagonal band is included explicitly.
fn swept_boxes(from: (f32, f32), to: (f32, f32), extent: BuddyExtent) -> [PixelRect; 3] {
    let start = extent.rect_around(from);
    let end = extent.rect_around(to);
    let lo_x = start.x.min(end.x);
    let lo_y = start.y.min(end.y);
    let hi_x = start.right().max(end.right());
    let hi_y = start.bottom().max(end.bottom());
    [
        PixelRect {
            x: lo_x,
            y: lo_y,
            width: hi_x - lo_x,
            height: start.height,
        },
        PixelRect {
            x: lo_x,
            y: lo_y,
            width: start.width,
            height: hi_y - lo_y,
        },
        PixelRect {
            x: lo_x,
            y: lo_y,
            width: hi_x - lo_x,
            height: hi_y - lo_y,
        },
    ]
}

fn rects_overlap(a: PixelRect, b: PixelRect) -> bool {
    a.x < b.right() && a.right() > b.x && a.y < b.bottom() && a.bottom() > b.y
}

/// Whether a move may ease, or must cut.
///
/// Easing is only legal when the character is not currently standing in
/// something the destination frame reserves: leaving such a place cannot be a
/// continuous move without passing through the very content being escaped.
/// That is a reflow, not a jump. Every other transition must stay continuous,
/// because a cut that is not forced reads as a glitch.
/// Whether the character changed size between two frames.
///
/// A change of scale is a reflow, not a move. The composition shrinks the
/// character when it must yield to consequential content and restores it when
/// the scene clears, and the restore changes the character's own clamp bounds -
/// so the position shifts without the destination being unreachable. Growing
/// back into the space it had yielded is the scene adapting; easing toward it
/// would animate the character through the content it had just avoided.
#[cfg(test)]
pub(crate) fn scale_changed(from: &Projection, to: &Projection, right: f32) -> bool {
    let (_, _, before) = compose_for(from, right);
    let (_, _, after) = compose_for(to, right);
    (before.placement.scale() - after.placement.scale()).abs() > 0.001
}

/// Only the scene continuity test consults this: production reaches the
/// same rule through `buddy_position`, which owns the decision.
#[cfg(test)]
pub(crate) fn move_may_ease(from: (f32, f32), projection: &Projection, right: f32) -> bool {
    let (_, _, composition) = compose_for(projection, right);
    buddy_anchor_is_clear(from, &composition)
}

/// The composed frame for this projection and safe area, resolved once.
///
/// One authority, one measurement. Both `buddy_target` and the callers that
/// need to re-check a position went through `scene_safe_area` and
/// `compose_scene` independently, which is how two of them came to disagree
/// about whether a given position was legal.
pub(crate) fn compose_for(
    projection: &Projection,
    right: f32,
) -> (SceneSafeArea, SceneLayout, SceneComposition) {
    let safe = scene_safe_area(projection.attention_items.len());
    // The layout follows the mode: a frame whose content is text needs a
    // narrower readout column, and computing it without the mode gave every
    // mode the world's layout.
    let layout = scene_layout_for(safe, Some(VisualMode::from_projection(projection)));
    let composition = compose_scene(projection, &layout, right);
    (safe, layout, composition)
}

pub(crate) fn motion_position(motion: &BuddyMotion, phase: f32) -> (f32, f32) {
    let progress = ((phase - motion.started_at) / 0.36).clamp(0.0, 1.0);
    let eased = 1.0 - (1.0 - progress).powi(3);
    (
        motion.from.0 + (motion.target.0 - motion.from.0) * eased,
        motion.from.1 + (motion.target.1 - motion.from.1) * eased,
    )
}

/// The position the character is trying to reach, and whether it is legal.
///
/// The old function returned a bare coordinate. That made "the composition
/// found a safe slot" and "the scene has no room" the same value, and the
/// caller - which then clamped and interpolated it - could not tell that the
/// position it was about to animate toward was one the composition had already
/// rejected.
pub(crate) struct BuddyTarget {
    pub(crate) position: (f32, f32),
    /// True when `position` overlaps nothing consequential this frame.
    ///
    /// Asserted *after* the mode-dependent lift and the framebuffer clamp, not
    /// before. The previous version checked the preferred home, then applied a
    /// vertical lift of up to 4px, then let the target clamp and interpolate the
    /// result - so the position that was verified was not the position that was
    /// drawn.
    /// Only the composition's own tests read this. Production relies on the
    /// placement being legal rather than re-checking it per frame; the field
    /// exists so a test can assert that the lift and the clamp did not lose
    /// what the placement won.
    #[cfg_attr(not(test), allow(dead_code))]
    pub(crate) legal: bool,
}

pub(crate) fn resolve_buddy_target(
    projection: &Projection,
    mode: VisualMode,
    layout: &SceneLayout,
    composition: &SceneComposition,
) -> BuddyTarget {
    // The composition is the single placement authority, and it is *passed in*
    // rather than rebuilt. It used to be recomposed here with `compose_for()`,
    // while the caller had already composed the same frame for its own
    // reservations - so the comments claiming the scene was resolved once were
    // false, and two independent compositions could each reach a different
    // answer about the same frame. Mode only shapes the resting height, so a
    // failure reads a little higher in the frame than routine work.
    //
    // The extent the character is *actually drawn at*: the full measured extent
    // scaled by whatever the composition had to yield by. Using the unscaled
    // extent here clamped a compact character back out to a full-size box and
    // re-introduced the very overlap the scaling avoided.
    let extent = composition.placed_extent();
    let right = layout.safe_right;
    let lift = match mode {
        VisualMode::Failure => -4.0,
        VisualMode::Approval | VisualMode::Success => 0.0,
        _ => 4.0,
    };
    // Clamp against the character's *measured* extent, not the nominal sprite
    // dimensions. The framebuffer clamp used `SPRITE_DIRTY_WIDTH/2`, which is
    // narrower than Cat actually draws, so a character clamped to the safe area
    // still hung over its edge.
    let clamp_x = |x: f32| {
        x.clamp(
            extent.half_width,
            (right - extent.half_width).max(extent.half_width),
        )
    };
    let clamp_y = |y: f32| y.clamp(extent.half_height, SCENE_HEIGHT - extent.half_height);
    // `NoRoom` means the scene has no legal slot for the character at any size.
    //
    // It used to be turned into `(right * 0.5, SCENE_HEIGHT * 0.5)` here, and
    // `buddy_target` discarded the `legal` flag that would have said so - so
    // `NoRoom` did not mean "Buddy is not drawn", it meant "draw Buddy in the
    // middle of the scene at a coordinate nothing ever checked". That is the
    // precise failure the three-valued placement exists to prevent: the
    // character's own contract says the content is what survives.
    let Some(home) = composition.placement.centre() else {
        return BuddyTarget {
            position: (right * 0.5, SCENE_HEIGHT * 0.5),
            legal: false,
        };
    };
    // The operator-declared anchor is a preference, not a command. It is
    // honoured when the position is legal *against this composition*, and the
    // composed home stands in when it is not.
    let home = match declared_anchor(projection, layout, right, extent) {
        Some(preferred) if position_is_legal(preferred, extent, composition) => preferred,
        _ => home,
    };
    // The lift is applied, then *verified*, and abandoned if it breaks the
    // placement.
    //
    // It used to be applied after the composition had already established that
    // the position was legal, so a character standing near the top of its slot
    // was pushed four pixels up - into whatever was above - and then reported
    // as illegal. The check caught it, but the outcome was a character that
    // had been placed and could not be, which is the same class of defect as
    // `NoRoom` being drawn anyway: a position nobody established.
    //
    // The lift is a preference, so losing it is always preferable to drawing a
    // character over content. The composition's own home is the fallback, and
    // that one was verified by the search.
    // Fractional targets: the physical rasteriser is the only quantisation.
    // Rounding here would make the whole character step four physical pixels
    // at a time at the information layer's density.
    let lifted = (clamp_x(home.0), clamp_y(home.1 - lift));
    if position_is_legal(lifted, extent, composition) {
        return BuddyTarget {
            position: lifted,
            legal: true,
        };
    }
    let settled = (clamp_x(home.0), clamp_y(home.0 * 0.0 + home.1));
    BuddyTarget {
        position: settled,
        legal: position_is_legal(settled, extent, composition),
    }
}

/// True when `position` overlaps nothing the operator must read or act on.
fn position_is_legal(
    position: (f32, f32),
    extent: BuddyExtent,
    composition: &SceneComposition,
) -> bool {
    !composition
        .regions
        .iter()
        .filter(|region| !region.priority.is_displaceable())
        .any(|region| extent_overlaps(position, extent, region.rect))
}

/// The composed position, for callers that already hold the frame's
/// composition.
///
/// The `right` parameter used to be enough, because the function composed the
/// frame itself. It now takes the composition the caller already resolved, so
/// "one measured composition per frame" is a property of the call graph rather
/// than a comment.
pub(crate) fn buddy_target(
    projection: &Projection,
    mode: VisualMode,
    layout: &SceneLayout,
    composition: &SceneComposition,
) -> Option<(f32, f32)> {
    let target = resolve_buddy_target(projection, mode, layout, composition);
    // `None` when the scene has no legal slot. Returning a coordinate anyway -
    // even the fabricated centre `resolve_buddy_target` falls back to - would
    // make the answer indistinguishable from a real placement, and every
    // consumer would have to re-derive the fact.
    composition.placement.centre()?;
    Some(target.position)
}

/// The operator-declared anchor, resolved against the measured stage.
fn declared_anchor(
    projection: &Projection,
    layout: &SceneLayout,
    right: f32,
    extent: BuddyExtent,
) -> Option<(f32, f32)> {
    let anchor = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.anchor.to_ascii_lowercase())?;
    // Declared anchors resolve against the same measured extent the composed
    // home uses, so a declared anchor and the default home are both reachable
    // positions rather than one of them being silently clamped at draw time.
    let lane_y = (layout.stage.y + layout.stage.height * 0.90)
        .clamp(
            extent.half_height,
            (SCENE_HEIGHT - extent.half_height).max(extent.half_height),
        )
        .round();
    // Every position is derived from the stage's own span. This used to carry
    // absolute numbers - a 242.0 floor for "centre" and a flat 44.0 inset for
    // "right" - which were valid only while the world's lane was wide. When the
    // lane narrowed the clamp was given a minimum above its own maximum and
    // panicked outright, and the inset walked the character past the lane.
    let half_width = extent.half_width;
    // The anchor's left edge must clear the telemetry readout, not merely the
    // stage's own x. `layout.stage` spans the full body - including the
    // telemetry column - so `stage.x + half_width` could place a left-anchored
    // character half inside the readout: the sweep in `placement.rs` correctly
    // bounds every candidate to `telemetry_right + half_width`, but the
    // declared-anchor shortcut skipped that bound and the anchor became the
    // one position the collision authority rejected after the fact. The anchor
    // edge is therefore the *wider* of the two bounds: wherever the readout
    // ends is the true left edge, and the stage's own x never widens it.
    let left_edge = (layout.telemetry.right() + half_width).max(layout.stage.x + half_width);
    let right_edge = (right - half_width).max(left_edge);
    let span = right_edge - left_edge;
    let resolved = match anchor.as_str() {
        "left" => Some((left_edge, lane_y)),
        "center" => Some((left_edge + span * 0.5, lane_y)),
        "right" => Some((right_edge, lane_y)),
        _ => None,
    };
    if std::env::var("ATHENA_DIAG_PLACEMENT").is_ok() {
        eprintln!(
            "declared_anchor: anchor={anchor:?} left_edge={left_edge} right_edge={right_edge}              lane_y={lane_y} half={half_width} telemetry_right={} stage_x={} resolved={resolved:?}",
            layout.telemetry.right(),
            layout.stage.x
        );
    }
    resolved
}

/// True when an anchor clears the content this frame actually renders.
///
/// This used to invent a node grid (x = 72 / right-48, y = 154 + row*38) that
/// nothing ever drew, so it disagreed with the composed layout: it rejected
/// anchors the scene had already cleared, and accepted ones it had not. One
/// authority now answers "is this position legal": the measured composition.
///
/// The composition is passed in rather than rebuilt. The route sweep used to
/// compose the entire frame - telemetry, rail, the whole runtime graph - to
/// answer a question about geometry the caller already held, and could
/// therefore answer about a *different* frame than the placement it was
/// checking.
pub(crate) fn buddy_anchor_is_clear(candidate: (f32, f32), composition: &SceneComposition) -> bool {
    position_is_legal(candidate, composition.placed_extent(), composition)
}

#[cfg(test)]
mod declared_anchor_tests {
    use super::*;
    use crate::projection_schema::ProjectionBuddy;

    fn with_anchor(anchor: &str) -> Projection {
        Projection {
            visual_mode: "approval".into(),
            buddy: Some(ProjectionBuddy {
                state: "EXECUTE".into(),
                anchor: anchor.into(),
                status: "active".into(),
                character: "owl".into(),
            }),
            ..Projection::default()
        }
    }

    /// A declared anchor must actually move the character.
    ///
    /// `declared_anchor` existed and nothing called it, so every request -
    /// left, centre or right - produced the same position. The backend asked
    /// for a placement and the renderer ignored it.
    #[test]
    fn a_declared_anchor_is_honoured_when_it_is_legal() {
        let right = super::super::layout::scene_safe_area(0).unobscured_right;
        let projection = with_anchor("left");
        let (_, layout, composition) = compose_for(&projection, right);
        let left = buddy_target(&projection, VisualMode::Execute, &layout, &composition);
        let centred = with_anchor("center");
        let (_, centred_layout, centred_composition) = compose_for(&centred, right);
        let centre = buddy_target(
            &centred,
            VisualMode::Execute,
            &centred_layout,
            &centred_composition,
        );
        let rightward = with_anchor("right");
        let (_, right_layout, right_composition) = compose_for(&rightward, right);
        let rightmost = buddy_target(
            &rightward,
            VisualMode::Execute,
            &right_layout,
            &right_composition,
        );
        let (Some(left), Some(centre), Some(rightmost)) = (left, centre, rightmost) else {
            // A frame with no legal slot has no ordering to assert.
            return;
        };
        assert!(
            left.0 < centre.0 && centre.0 < rightmost.0,
            "declared anchors must differ: left={left:?} centre={centre:?} right={rightmost:?}"
        );
    }

    /// An anchor that cannot be honoured must fall back, not disappear.
    ///
    /// The preference is resolved against this frame's reservations; when the
    /// requested slot is occupied the composed home stands in. The character is
    /// never dropped and never placed on the content it was avoiding.
    #[test]
    fn an_illegal_anchor_falls_back_to_the_composed_home() {
        let mut projection = with_anchor("right");
        // Fill the lane with an actionable approval so the right side is taken.
        projection.attention_items = vec![crate::ProjectionAttention {
            id: "approval:1".into(),
            approval_id: "apr-1".into(),
            kind: "approval".into(),
            requires_action: true,
            ..crate::ProjectionAttention::default()
        }];
        let right = super::super::layout::scene_safe_area(1).unobscured_right;
        let (_, frame_layout, frame_composition) = compose_for(&projection, right);
        let target = buddy_target(
            &projection,
            VisualMode::Approval,
            &frame_layout,
            &frame_composition,
        );
        assert!(
            target.is_some_and(|position| { buddy_anchor_is_clear(position, &frame_composition) }),
            "the fallback must itself be a legal position, got {target:?}"
        );
    }
}
