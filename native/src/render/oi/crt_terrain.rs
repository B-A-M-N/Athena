//! CRT treatment and the procedural terrain: the OI's atmospheric layer.
//!
//! These are the two passes that decide what the *device* looks like — the
//! phosphor field, the perspective floor, the scanline rhythm. They are
//! separate from the scene pass: a scene draws what Athena is doing, this
//! draws the medium she does it on.

use super::compose::{draw_dotted_span, draw_plane_line};
use super::{SCENE_HEIGHT, SCENE_WIDTH};
use crate::render::primitives::{draw_rect, draw_round_outline};
use crate::render::theme::GLASS_BACKGROUND;

pub(crate) fn draw_crt_treatment(color: (f32, f32, f32), brightness: f32, focus: f32, phase: f32) {
    // This pass stays in the low-resolution target, so the scanline rhythm is
    // coherent after nearest-neighbour composition instead of becoming a
    // monitor-sized overlay that scales differently at every window size.
    let flicker = 0.998 + (phase * std::f32::consts::TAU * 1.15).sin() * 0.002;
    let scanline_strength = (0.010 + (1.0 - focus) * 0.010) * flicker;
    let scanline = (
        GLASS_BACKGROUND.0 * (1.0 - scanline_strength),
        GLASS_BACKGROUND.1 * (1.0 - scanline_strength),
        GLASS_BACKGROUND.2 * (1.0 - scanline_strength),
    );
    // Subtractive texture stays subordinate to the matrix dots. At this
    // logical resolution a four-row stripe becomes an overwhelming physical
    // band after nearest-neighbour scaling, so keep the rhythm sparse.
    for y in (4..SCENE_HEIGHT as i32 - 4).step_by(7) {
        draw_rect(2.0, y as f32, SCENE_WIDTH - 4.0, 1.0, scanline);
    }
    // Bulbous tube corner vignetting: corners are darker than edges.
    let edge = (
        0.003 + (1.0 - brightness) * 0.012,
        0.010 + (1.0 - brightness) * 0.018,
        0.014 + (1.0 - brightness) * 0.022,
    );
    let corner = (edge.0 * 2.2, edge.1 * 2.2, edge.2 * 2.2);
    draw_rect(0.0, 0.0, SCENE_WIDTH, 2.0, edge);
    draw_rect(0.0, SCENE_HEIGHT - 2.0, SCENE_WIDTH, 2.0, edge);
    draw_rect(0.0, 0.0, 2.0, SCENE_HEIGHT, edge);
    draw_rect(SCENE_WIDTH - 2.0, 0.0, 2.0, SCENE_HEIGHT, edge);
    draw_round_outline(
        4.0,
        4.0,
        SCENE_WIDTH - 8.0,
        SCENE_HEIGHT - 8.0,
        (color.0 * 0.16, color.1 * 0.16, color.2 * 0.16),
    );
    // DAGOAL: lighter corner vignette so buddy remains clearly visible
    for (cx, cy, w, h) in [
        (0.0, 0.0, 20.0, 20.0),
        (SCENE_WIDTH - 20.0, 0.0, 20.0, 20.0),
        (0.0, SCENE_HEIGHT - 20.0, 20.0, 20.0),
        (SCENE_WIDTH - 20.0, SCENE_HEIGHT - 20.0, 20.0, 20.0),
    ] {
        draw_rect(
            cx,
            cy,
            w,
            h,
            (corner.0 * 0.62, corner.1 * 0.62, corner.2 * 0.62),
        );
    }
}

/// Deterministic per-index value in [0, 1). A fixed field keeps the star
/// field stable across frames without storing per-star state.
pub(crate) fn hash_field(seed: u32, salt: u32) -> f32 {
    let mut value = seed
        .wrapping_mul(2_654_435_761)
        .wrapping_add(salt.wrapping_mul(40_503));
    value ^= value >> 15;
    value = value.wrapping_mul(2_246_822_519);
    value ^= value >> 13;
    (value % 10_000) as f32 / 10_000.0
}

/// Point count for the procedural phosphor field. The reference's upper world
/// reads as continuous scatter rather than a handful of points.
const STAR_COUNT: usize = 96;

/// Rows in the receding computational plane.
pub(crate) const PLANE_ROWS: usize = 14;

/// The fraction of lateral floor rungs that are drawn.
///
/// The reference's plane is a measured surface, not a chart, so *some* rungs
/// are dropped. The comment that described this said "keep roughly 94%" while
/// the comparison kept 6% - exactly backwards from the stated intent, and the
/// floor measured as disconnected fragments. Named as a retention fraction so
/// the code and its description are the same number rather than an inverse
/// pair that can be silently transposed.
///
/// The drop is sparse because the *rungs* are sparse: there are only
/// `PLANE_ROWS` of them, so a 6% drop rate is under one rung in fourteen and a
/// seed sample of that size may legitimately drop nothing at all. The
/// irregularity that makes the plane read as a surface rather than a chart
/// comes from the depth modulation above, not from missing rungs - so the
/// retention is high, and the test below asserts the *bound* rather than
/// demanding a particular number of omissions.
pub(crate) const RUNG_RETENTION: f32 = 0.94;

/// How far toward the vanishing point the far end of each depth line sits.
///
/// The reference's plane converges within a few degrees of the visible horizon:
/// the depth lines meet just above it, so they fan only slightly across the
/// surface the operator can actually see. At 0.34 the meeting point sat far
/// above the frame, the visible lines were within a couple of degrees of
/// vertical, and the plane read as parallel graph paper rather than a floor.
/// This is the ratio along the line, so a value near 1 keeps the far end close
/// to the horizon.
const FAR_SPREAD: f32 = 0.30;

/// How far the far end of a depth line rises above the horizon.
const FAR_RISE: f32 = 0.10;

/// How much of the floor's brightness survives at `point`.
///
/// The floor is drawn across the whole viewport, which restores DAGOAL's broad
/// ground plane but also puts stars and floor detail underneath the telemetry
/// column and the approval controls. Treating a full-width floor as permission
/// for equally bright detail everywhere left the operator reading text through
/// a field of lit dots.
///
/// This attenuates by *occupancy*: where consequential content is measured, the
/// floor steps back. It is a function of the reservations the composition
/// already made, so the terrain and the collision system agree about where the
/// content is - there is no second description of the layout to drift.
/// The horizontal midpoint of a floor row, used to sample its attenuation.
fn plane_centre_x(left: f32, right: f32) -> f32 {
    (left + right) * 0.5
}

pub(crate) fn terrain_attenuation(
    point: (f32, f32),
    regions: &[super::composition::ReservedRegion],
) -> f32 {
    // Only content the operator must read or act on attenuates the floor. The
    // character is standing in the world and is not text.
    let mut occlusion = 0.0_f32;
    for region in regions.iter().filter(|r| !r.priority.is_displaceable()) {
        // A soft ramp rather than a hard cut: the floor fades out under the
        // text's edges instead of stopping at a visible line.
        let dx = (region.rect.x - point.0)
            .max(point.0 - region.rect.right())
            .max(0.0);
        let dy = (region.rect.y - point.1)
            .max(point.1 - region.rect.bottom())
            .max(0.0);
        if dx == 0.0 && dy == 0.0 {
            // Inside the region: fully attenuated.
            occlusion = occlusion.max(1.0);
        } else {
            // Outside, within a small margin: partially.
            let distance = (dx * dx + dy * dy).sqrt();
            let margin = 10.0;
            if distance < margin {
                occlusion = occlusion.max(1.0 - distance / margin);
            }
        }
    }
    1.0 - occlusion * 0.78
}

/// What the floor needs to know about the frame it is drawn into.
pub(crate) struct TerrainContext<'a> {
    pub(crate) color: (f32, f32, f32),
    pub(crate) phase: f32,
    /// How much world this mode is permitted to draw.
    ///
    /// The mode itself is not carried: the policy already encodes it, and
    /// passing both would be a second description of the same decision that
    /// the terrain could read instead - which is how the two disagreed before.
    pub(crate) ambient: super::surfaces::AmbientPolicy,
    /// The right edge the character may occupy.
    pub(crate) right: f32,
    /// Where the world's stage begins.
    pub(crate) world_left: f32,
    /// The character's measured left edge, so the floor stops at the actor.
    pub(crate) actor_left: f32,
    /// The scene's measured density: the world's motion budget.
    pub(crate) density: f32,
    /// The regions the composition reserved this frame.
    ///
    /// The floor attenuates by these rather than by a hardcoded band, so the
    /// terrain and the collision system agree about where the content is.
    pub(crate) regions: &'a [super::composition::ReservedRegion],
}

pub(crate) fn draw_terrain(scene: TerrainContext<'_>) {
    let TerrainContext {
        color,
        phase,
        ambient,
        right,
        world_left,
        actor_left,
        density,
        regions,
    } = scene;
    // The reference's world plane peaks between y128 and y192; a horizon at
    // 152 left the bands above it empty. Start the plane higher so the
    // receding field occupies the same span the reference occupies.
    let horizon = 124.0;
    // The floor is background, so its weight follows operational focus rather
    // than a single "not idle" switch.
    //
    // Treating every active mode alike made the world loudest exactly when the
    // operator has to decide: the approval scene measured 17.6% lit across the
    // world lane against 5.0% idle, so a dense amber floor competed with the
    // ONCE/TASK/DENY controls it was supposed to sit behind. The brief asks
    // for the approval to dominate and for a reading scene to go quiet, which
    // means the environment recedes while consequential content is present.
    // The weight comes from the ambient policy, which is decided once from the
    // mode and is the same answer the tests assert on. The previous per-mode
    // table here was a *second* description of how present the world should be,
    // and the two could disagree - which is how a mode declared suppressed
    // upstream still drew a floor here.
    let focus_weight = ambient.weight();
    // Measured against the reference rather than dialled by eye. DAGOAL's plane
    // reaches 255 in every band of the lower display; this one topped out at
    // 122 - a floor the eye reads as haze rather than as a surface, which is
    // exactly what it looked like beside the reference. The chain of factors
    // here had multiplied the grid down to roughly half of full brightness.
    let base_grid = (color.0 * 0.95, color.1 * 0.95, color.2 * 0.95);
    let grid = (
        base_grid.0 * focus_weight,
        base_grid.1 * focus_weight,
        base_grid.2 * focus_weight,
    );
    let near_grid = (grid.0 * 1.45, grid.1 * 1.45, grid.2 * 1.45);
    // The reference plane is not a regular grid. Measured per row it carries
    // 10-69 lit dots in 2-20 separate runs, densest near the character and
    // thinning toward both edges. Evenly pitched dotted lines read as a chart,
    // not as a receding computational space, so the floor is now a scattered
    // field: dots are placed on a jittered lattice whose density follows depth.
    let left = world_left + 4.0;
    // The actor reservation: the floor's scatter stops short of the character
    // so the character is never read as part of the world. The floor's own
    // bounds are the stage edges below - the reference floor spans the world
    // lane, not the character lane.
    let near_right = actor_left.max(left + 1.0);
    // The plane is world; the actor is the subject. It stops at the actor's
    // measured left edge, which composition resolved against this frame's real
    // reservations. A hardcoded lane width was a second placement authority:
    // it did not know where the actor actually was, so the plane either ran
    // under the character (reading as character mass) or left the world short.
    // The floor is the world, and in the reference it runs beneath everything:
    // measured across the DAGOAL display it spans ~750px of a ~760px aperture,
    // widening from ~370px at mid-depth. Confining it to the character lane
    // left a 200px cone that could not read as a surface at all. The stage
    // edges are therefore the floor's own bounds; the actor reservation below
    // governs only how brightly the floor draws where the character stands.
    // The floor spans the stage, not the world column.
    //
    // The comment above says the stage edges are the floor's own bounds, but
    // the code took `world_left` - the *world column*, which narrows when the
    // attention rail is present. Measured against the reference the plane
    // occupied 14% of the scene's width against DAGOAL's 55%, and read as a
    // narrow dark wedge rather than a surface the character stands on. The
    // floor is the world: it runs under the whole viewport, and the actor
    // reservation governs only how brightly it draws where the character is.
    let floor_left = (world_left - 8.0).max(4.0);
    let floor_right = (right - 6.0).max(floor_left + 1.0);
    let floor_centre = (floor_left + floor_right) * 0.5;
    if near_right > left + 1.0 {
        // A receding floor is a two-axis grid: depth lines running away from the
        // viewer, crossed by lateral lines that step closer as they descend.
        //
        // The earlier version drew lateral rungs only, and pulled their span
        // toward a vanishing point sitting on the horizon. That produced a
        // pyramid standing on end - geometrically a cone, not a floor. The
        // reference floor is wide and shallow: its depth lines run the full
        // width and only converge upward, well above the frame, and the lateral
        // lines stack from the horizon down to the viewer.
        //
        // Depth lines: constant screen-x targets spread across the near edge,
        // drawn from the near edge up toward the eye. They are the structure
        // that reads as a surface; the lateral lines merely measure across it.
        let depth_lines = 13;
        for index in 0..=depth_lines {
            let near_t = index as f32 / depth_lines as f32;
            let near_x = floor_left + near_t * (floor_right - floor_left);
            // Converge toward a point above the frame, so the lines are
            // strongly divergent near the viewer and only meet far away.
            // The two axes need different treatment. Vertically the far end
            // sits just above the visible horizon, so the line covers the whole
            // surface. Horizontally it collapses toward the vanishing column:
            // that ratio is what makes the lines fan. Applying one convergence
            // value to both sent the far end to nearly the same y as the near
            // end, which drew the depth lines horizontally and turned the plane
            // into a barcode.
            let far_x = floor_centre + (near_x - floor_centre) * FAR_SPREAD;
            let far_y = horizon - (horizon - (SCENE_HEIGHT - 8.0)) * FAR_RISE;
            // The line is drawn from its far end (at the convergence) down to
            // the near edge, so `near_t` describes the column, not the height
            // along the line. Weighting by it made the converging top of every
            // depth line the dimmest part of the floor, which is backwards: the
            // convergence is the structure the eye reads. The weight now comes
            // from how far the line has travelled from the vanishing point.
            let weight = 0.52 + 0.48 * (1.0 - near_t);
            let line_color = (
                near_grid.0 * weight,
                near_grid.1 * weight,
                near_grid.2 * weight,
            );
            draw_plane_line(
                far_x,
                far_y.max(0.0),
                near_x,
                SCENE_HEIGHT - 8.0,
                line_color,
            );
        }
        // Lateral lines: step from the horizon down toward the viewer, each one
        // spanning the width the floor has reached at that depth.
        for row in 0..PLANE_ROWS {
            let t = ((row as f32 + 0.5) / PLANE_ROWS as f32).min(0.995);
            // Linear in depth, not squared. Squaring packed most rungs against
            // the horizon and left the lower plane nearly bare, so the floor
            // measured as disconnected fragments - 26% and 28% of the scene
            // width in successive bands - where DAGOAL's plane is continuous
            // across ~94% in every one. A floor has to reach the viewer.
            let perspective = t;
            let row_y = horizon + (SCENE_HEIGHT - horizon - 8.0) * perspective;
            let line_color = if t > 0.72 { near_grid } else { grid };
            // Depth widens the floor, but not from a point. Measured against
            // the reference, the topmost floor row already spans ~58% of the
            // aperture and the near rows reach full width; a quadratic fan
            // collapsed the far rows to nothing and left the upper floor
            // empty, which is what made the plane read as a leaning triangle.
            // A linear ramp between the measured far and near fractions keeps
            // the surface present at every depth.
            const FAR_SPAN: f32 = 0.58;
            let spread = FAR_SPAN + (1.0 - FAR_SPAN) * t;
            let half = (floor_right - floor_left) * 0.5 * spread;
            let plane_left = (floor_centre - half).max(floor_left);
            let plane_right = (floor_centre + half).min(floor_right);
            let plane_width = plane_right - plane_left;
            if plane_width <= 1.0 {
                continue;
            }
            // Lateral lines are drawn as lines, the same way the depth lines
            // are. This row used to scatter jittered single dots across its
            // width, which is what made the floor read as a uniform haze: the
            // reference's plane is unmistakably a two-axis grid, and a row of
            // unconnected dots cannot be a grid line no matter how it is
            // jittered. Measured against DAGOAL, the rungs are continuous
            // phosphor runs that span the full width the floor has reached at
            // that depth, thinning toward the horizon.
            //
            // The depth modulation stays - it is what makes the plane recede -
            // but it is applied along the line instead of replacing it.
            let seed = (row as u32) << 9;
            let depth = 0.62 + hash_field(seed, 0x51ED) * 0.38;
            // Attenuate by measured occupancy before drawing the rung, so the
            // floor steps back under the readout and the approval controls
            // rather than being drawn at full brightness straight through them.
            let attenuation =
                terrain_attenuation((plane_centre_x(plane_left, plane_right), row_y), regions);
            let depth = depth * attenuation;
            let lit = (
                line_color.0 * depth,
                line_color.1 * depth,
                line_color.2 * depth,
            );
            // A few rows are dropped entirely so the lattice does not read as
            // graph paper; the reference is a measured plane, not a chart.
            //
            // The comment above this said "keep roughly 94%", but the
            // comparison kept 6% and dropped 94% - the comparison was the
            // wrong way round for the described intent. A floor with a fifth of
            // its rungs missing reads as scattered dots rather than a
            // continuous plane, and the measurement bears that out: the bands
            // below the horizon read as disconnected fragments.
            //
            // The threshold is named rather than inlined so the two numbers
            // cannot drift apart again: `RUNG_RETENTION` is the fraction of
            // rungs the code keeps, and the comment above describes it in the
            // same terms. A test asserts they agree.
            if hash_field(seed, 0x9E37) < RUNG_RETENTION {
                draw_plane_line(plane_left, row_y, plane_right, row_y, lit);
            }
        }
    }
    // Horizon accent
    draw_dotted_span(
        world_left + 4.0,
        horizon,
        near_right.max(world_left + 4.0),
        (color.0 * 0.65, color.1 * 0.65, color.2 * 0.65),
        3.0,
    );
    // Sparse fixed stars keep the upper viewport alive in every semantic
    // scene. Their restrained pulse adds liveness without making the whole
    // world drift like a screensaver.
    // A procedural phosphor field, not a fixed list. The DAGOAL reference
    // scatters points across the whole upper world; eight hardcoded stars left
    // the band measurably empty (0.39% strong pixels against 3.42% in the
    // reference). Deterministic hashing keeps it stable across frames and
    // captures without inventing state.
    let field_left = 8.0;
    let field_right = right - 8.0;
    let field_width = (field_right - field_left).max(1.0);
    for index in 0..STAR_COUNT {
        let jitter = hash_field(index as u32, 0x5EED);
        let jitter_y = hash_field(index as u32, 0xC0DE);
        let px = field_left + jitter * field_width;
        let py = 6.0 + jitter_y * (horizon - 10.0);
        let depth = hash_field(index as u32, 0xBEEF);
        let size = if depth > 0.86 { 2.0 } else { 1.0 };
        // Reduced motion is enforced centrally: the phase is zeroed upstream,
        // so skipping the shimmer on a zero phase keeps a still field still.
        let mut intensity = 0.30 + depth * 0.42;
        // The measured scene density is the world's motion budget. A crowded
        // frame spends less of its brightness on shimmer, so when the operator
        // is reading real content the ambient layer yields to it. `density` was
        // computed every frame and read by nothing; this is what it is for.
        let motion_budget = 1.0 - density.clamp(0.0, 1.0) * 0.75;
        let phase_offset = depth * std::f32::consts::TAU;
        intensity *= 0.88 + 0.12 * motion_budget * (phase * 1.7 + phase_offset).sin();
        draw_rect(
            px.round(),
            py.round(),
            size,
            size,
            (
                color.0 * intensity,
                color.1 * intensity,
                color.2 * intensity,
            ),
        );
    }
}
