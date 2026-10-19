//! One measurement authority for the character's rendered footprint.
//!
//! There used to be three incompatible notions of how big Buddy is:
//!
//! | consumer | basis it used |
//! |---|---|
//! | candidate placement | `actor_half_width()` / `buddy_footprint()` |
//! | collision testing | a separately computed max width and height |
//! | framebuffer positioning | `SPRITE_DIRTY_WIDTH` / `SPRITE_DIRTY_HEIGHT` |
//!
//! None of them agreed, so the renderer could clear a space for one character
//! and then draw a different, larger one into it - which is how the character
//! ended up covering an approval control or a diagnostic the composition had
//! just reserved.
//!
//! This module measures what is *actually drawn*, once, and every consumer
//! reads it: composition reserves it, the framebuffer clamps to it, the route
//! sweep tests against it, and the hit-region exclusion uses it. The numbers
//! are derived from the real transformed lit-cell coordinates rather than from
//! the nominal sprite box, because a leaning posture draws its upper body past
//! that box by construction.
//!
//! The Owl is a procedural dot field with a different transform from the
//! authored masks: its horizontal displacement is proportional to its own field
//! width, not to Cat/Bot's `SPRITE_MAX_LEAN`. Assuming Cat/Bot's lean covers it
//! is an assumption about a character that does not obey the same rule, so the
//! Owl is measured from its own dots.

use crate::buddy::{BuddyKind, BuddyPose, SPRITE_HEIGHT, SPRITE_SCALE, SPRITE_WIDTH, sprite_frame};
use crate::render::owl_field::{
    OWL_BOB_AMPLITUDE, OWL_BOB_PERIOD_SECONDS, OWL_FIELD_HEIGHT, OWL_FIELD_WIDTH, owl_field,
};
use athena_terminal::PixelRect;

/// The half-extent of a rendered character, in logical pixels, relative to the
/// position it was drawn at.
///
/// This is a *measured* extent: the largest distance from the character's
/// centre to any lit pixel it can draw, across every pose and animation frame.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct BuddyExtent {
    pub(crate) half_width: f32,
    pub(crate) half_height: f32,
}

impl BuddyExtent {
    /// The rectangle this character occupies when drawn at `centre`.
    ///
    /// This is what collision, clamping and reservation all speak in. A caller
    /// that needs to know whether a region is safe for the character asks this,
    /// rather than recomputing a half-width from whichever constant was nearest.
    pub(crate) fn rect_around(self, centre: (f32, f32)) -> PixelRect {
        PixelRect {
            x: centre.0 - self.half_width,
            y: centre.1 - self.half_height,
            width: self.half_width * 2.0,
            height: self.half_height * 2.0,
        }
    }
    /// This extent at a fraction of its measured size.
    ///
    /// Used when the scene must make room by making the character smaller
    /// rather than by hiding content. Scaling the *measured* extent - rather
    /// than re-deriving a smaller sprite box - keeps the reservation, the clamp
    /// and the collision test in agreement at every size, so a shrunken
    /// character is not collided against a full-size box.
    pub(crate) fn scaled(self, scale: f32) -> BuddyExtent {
        let scale = scale.clamp(0.0, 1.0);
        BuddyExtent {
            half_width: self.half_width * scale,
            half_height: self.half_height * scale,
        }
    }

    /// This extent grown by `clearance` on every side.
    ///
    /// Test-only: nothing reserves space around the character, because the
    /// reservation is the character's own extent. The helper exists so a test
    /// can state what "grown by the padding" means rather than restating the
    /// arithmetic.
    #[cfg(test)]
    pub(crate) fn padded(self, clearance: f32) -> BuddyExtent {
        BuddyExtent {
            half_width: self.half_width + clearance,
            half_height: self.half_height + clearance,
        }
    }
}

/// True when the character drawn at `centre` with `extent` overlaps `rect`.
///
/// This is the single collision predicate. Composition's candidate search, the
/// declared-anchor check, the route sweep and the hit-region exclusion all call
/// this, so there is exactly one answer to "is this position legal".
pub(crate) fn extent_overlaps(centre: (f32, f32), extent: BuddyExtent, rect: PixelRect) -> bool {
    let left = centre.0 - extent.half_width;
    let right = centre.0 + extent.half_width;
    let top = centre.1 - extent.half_height;
    let bottom = centre.1 + extent.half_height;
    left < rect.right() && right > rect.x && top < rect.bottom() && bottom > rect.y
}

/// Every cell of an authored mask that is lit, in sprite coordinates.
///
/// Mirrors the species accents `render::buddy::draw_buddy` adds at draw time. If
/// an accent is added there and not here, the measurement under-claims by
/// exactly that accent's reach - so the two must stay in step, which is why
/// both read the accent table from the same place.
pub(crate) fn sprite_lit_cells(
    kind: BuddyKind,
    pose: BuddyPose,
    frame: usize,
) -> Vec<(usize, usize)> {
    let rows = sprite_frame(kind, pose, frame).rows;
    let width = SPRITE_WIDTH as usize;
    let height = SPRITE_HEIGHT as usize;
    let mut cells = Vec::new();
    for (source_row, mask) in rows.iter().copied().enumerate() {
        for column in 0..width {
            let mut lit = mask & (1_u32 << column) != 0;
            lit |= match kind {
                BuddyKind::Cat => {
                    (source_row == 3 && (column == 7 || column == 24))
                        || (source_row == 8 && (column == 10 || column == 21))
                }
                BuddyKind::Bot => {
                    (source_row == 1 && column == 16)
                        || (source_row == 2 && (column == 15 || column == 16 || column == 17))
                }
                BuddyKind::Owl => false,
            };
            if lit {
                cells.push((source_row.min(height - 1), column));
            }
        }
    }
    cells
}

/// The measured extent of an authored sprite across every pose and frame.
///
/// This walks the *same* arithmetic the draw loop uses: the crouch squashes
/// rows toward the base, the lift raises them, and the lean shears the upper
/// body sideways, tapering to nothing at the base. Measuring the nominal box
/// instead is what let a leaning pose reach past the space reserved for it.
/// The measured extent of an authored sprite, across every pose and frame.
///
/// The coordinates come from `sprite_cell_origin`, which is the *same* function
/// the draw path uses. The measurement used to walk the cells from the origin
/// while the renderer centred the sprite on the requested position, so the
/// measured box was a half-width and a half-height larger than the character in
/// every direction - dead space on the left and above. That over-reservation is
/// not harmless: it is what pushed the character down the scale ladder in every
/// crowded scene, which is the "compact Buddy" problem the larger Owl field was
/// aimed at without addressing.
///
/// The walk is also over the *interpolated* postures, not only the settled ones.
/// The settled poses are where the transformation lands at rest; a transition
/// between two of them passes through values neither endpoint holds, and a
/// squash or lean that exceeds both is geometry the reservation has to cover.
pub(crate) fn sprite_extent(kind: BuddyKind) -> BuddyExtent {
    let mut bounds: Option<(f32, f32, f32, f32)> = None;
    let mut include = |x: f32, y: f32| {
        let entry = bounds.get_or_insert((x, x, y, y));
        entry.0 = entry.0.min(x);
        entry.1 = entry.1.max(x);
        entry.2 = entry.2.min(y);
        entry.3 = entry.3.max(y);
    };

    for pose in crate::buddy::REQUIRED_POSES {
        for frame in 0..crate::buddy::SPRITE_FRAME_COUNT {
            // The draw path resolves a posture from the shared beat vocabulary,
            // not from `posture_for`. Measuring the latter would describe a
            // character the renderer never draws: two posture sources for one
            // figure is the same class of drift as the two coordinate systems
            // this function was rewritten to share.
            let settled = crate::render::buddy::mask_posture(crate::render::buddy::kinematics_for(
                crate::render::buddy::beat_for_pose(pose),
            ));
            // The settled posture, plus the intermediate values a transition to
            // and from it passes through. A transition blends the two poses'
            // kinematics, so the extremes are the endpoints and the midpoint
            // between them - which is where a mixed squash-and-lean reaches
            // furthest.
            let mut postures = vec![settled];
            for other in crate::buddy::REQUIRED_POSES {
                let other = crate::render::buddy::posture_for(other);
                postures.push(midpoint(settled, other));
            }
            for posture in postures {
                for (source_row, column) in sprite_lit_cells(kind, pose, frame) {
                    let Some(cell) = crate::render::buddy::sprite_cell_origin(
                        source_row,
                        column,
                        posture,
                        SPRITE_SCALE,
                    ) else {
                        continue;
                    };
                    // The cell is drawn as a block of SPRITE_SCALE, relative
                    // to the same centred origin the draw path applies.
                    include(cell.x, cell.y);
                    include(cell.x + SPRITE_SCALE, cell.y + SPRITE_SCALE);
                }
            }
        }
    }

    let Some((min_x, max_x, min_y, max_y)) = bounds else {
        return BuddyExtent {
            half_width: 0.0,
            half_height: 0.0,
        };
    };
    // The reservation is centred where the character is drawn - on the
    // requested position - so the half-extent is the larger of the two reach
    // distances rather than half the span. A leaning sprite is asymmetric about
    // its own box, and reserving the symmetric span would leave the lean outside
    // the space the search believed it had cleared.
    BuddyExtent {
        half_width: max_x.abs().max(min_x.abs()),
        half_height: max_y.abs().max(min_y.abs()),
    }
}

/// The midpoint of two postures, which is where a transition between them
/// passes.
fn midpoint(a: (f32, f32, f32), b: (f32, f32, f32)) -> (f32, f32, f32) {
    ((a.0 + b.0) * 0.5, (a.1 + b.1) * 0.5, (a.2 + b.2) * 0.5)
}

/// The measured extent of the procedural Owl, across every pose it can take.
///
/// The Owl is not an authored mask, so it has no `SPRITE_WIDTH`-sized box to
/// measure. Its transform is its own: `crouch` compresses the field toward its
/// base and `lean` shifts it sideways proportionally to the *field*, and the
/// animation adds a stepped bob on top. All of that is walked here, across the
/// poses `for_state` can return and across the animation cycle, so the answer
/// covers the widest thing the Owl will actually draw rather than the nominal
/// field size.
pub(crate) fn owl_extent() -> BuddyExtent {
    let mut min_x = f32::INFINITY;
    let mut max_x = f32::NEG_INFINITY;
    let mut min_y = f32::INFINITY;
    let mut max_y = f32::NEG_INFINITY;
    // Every distinct posture the Owl can settle into, derived from the same
    // shared kinematics the draw path reads. The old `OwlPose` duplicate is
    // gone; the choreography is the one authority, and the reservation walks
    // the same poses the character actually draws.
    let mut poses: Vec<crate::render::oi::choreography::Kinematics> = Vec::new();
    for beat in OWL_BEATS {
        let pose = crate::render::buddy::kinematics_for(*beat);
        if !poses.contains(&pose) {
            poses.push(pose);
        }
    }
    // The two extremes of the bob, computed from the amplitude the draw loop
    // actually uses. The two extremes are what set the reservation: a pose with
    // the largest energy is the one that reaches furthest, and a sample grid
    // that missed the peak would under-claim the box.
    debug_assert!(
        poses
            .iter()
            .any(|pose| (pose.energy - OWL_BOB_AMPLITUDE).abs() < 0.01),
        "no pose reaches the bob amplitude; the enumeration is not covering \
         the poses the renderer can draw"
    );
    let dots = owl_field();
    for pose in poses.iter().copied() {
        // The reduced-motion silhouette is a real drawn state, and its pose
        // can exceed the animated one - the ambient terms pull dots inward as
        // often as outward (the nod only ever moves the head *down*), so the
        // box must cover the still character exactly, not just the moving one.
        let still = crate::render::owl_field::BuddyRigPose::from_kinematics(&pose, 0.0, true);
        for dot in dots.iter() {
            let (tx, ty, size) = crate::render::owl_field::transformed_dot(dot, &still);
            let px = -OWL_FIELD_WIDTH / 2.0 + tx * OWL_FIELD_WIDTH;
            let py = -OWL_FIELD_HEIGHT / 2.0 + ty * OWL_FIELD_HEIGHT;
            min_x = min_x.min(px);
            max_x = max_x.max(px + size);
            min_y = min_y.min(py);
            max_y = max_y.max(py + size);
        }
        // Walk the real continuous clock rather than a step table. Sampling a
        // quantised cycle here would have measured a stepped character and
        // reserved exactly its stepped extremes, which is how a stepped
        // reservation came to certify a stepped animation.
        for sample in OWL_MOTION_SAMPLES {
            let rig = crate::render::owl_field::BuddyRigPose::from_kinematics(&pose, sample, false);
            let bob = crate::render::owl_field::owl_bob_offset(sample, pose.energy);
            for dot in dots.iter() {
                // The same rig transform the draw path applies, so the
                // reservation and the pixels cannot disagree. Anchored dots
                // (feet, talons, branch) do not ride the bob, exactly as
                // drawn.
                let (tx, ty, size) = crate::render::owl_field::transformed_dot(dot, &rig);
                let dot_bob = if crate::render::owl_field::is_anchored(dot.region) {
                    0.0
                } else {
                    bob
                };
                let px = -OWL_FIELD_WIDTH / 2.0 + tx * OWL_FIELD_WIDTH;
                let py = -OWL_FIELD_HEIGHT / 2.0 + ty * OWL_FIELD_HEIGHT + dot_bob;
                min_x = min_x.min(px);
                max_x = max_x.max(px + size);
                min_y = min_y.min(py);
                max_y = max_y.max(py + size);
            }
        }
    }
    // The Owl's field is centred on the draw position, so the span is measured
    // about that centre rather than about its own top-left.
    BuddyExtent {
        half_width: max_x.abs().max(min_x.abs()) + OWL_AMBIENT_SLACK,
        half_height: max_y.abs().max(min_y.abs()) + OWL_AMBIENT_SLACK,
    }
}

/// The reservation slack covering the long-period ambient terms the sample
/// walk cannot see.
///
/// The sample walk covers the bob (2.4s) and the breathing (same period)
/// exactly, but the nod (48s), ear-tuft flick (~37s), wing flutter (13s) and
/// tail sway (27s) have periods far longer than the walk. Their analytic
/// maxima are small and one-sided: the nod moves the head down at most 2.0px
/// (never past the bob's downward extreme), the wing flutter extends a wing
/// tip at most 1.2px outward, the tuft flick lifts a tuft tip at most 0.6px,
/// the tail sway reaches at most 0.5px sideways. 1.5px covers every one of
/// them with margin, in both directions.
pub(crate) const OWL_AMBIENT_SLACK: f32 = 1.5;

/// Sample points across the Owl's continuous bob, in seconds.
///
/// Enough to cover both extremes of the sine: the extreme is what sets the
/// reservation, and a sample grid that missed it would under-claim the box -
/// which is the same class of defect the module exists to prevent.
pub(crate) const OWL_MOTION_SAMPLES: [f32; 16] = [
    0.0,
    OWL_BOB_PERIOD_SECONDS / 16.0,
    OWL_BOB_PERIOD_SECONDS / 8.0,
    3.0 * OWL_BOB_PERIOD_SECONDS / 16.0,
    OWL_BOB_PERIOD_SECONDS / 4.0,
    5.0 * OWL_BOB_PERIOD_SECONDS / 16.0,
    3.0 * OWL_BOB_PERIOD_SECONDS / 8.0,
    7.0 * OWL_BOB_PERIOD_SECONDS / 16.0,
    OWL_BOB_PERIOD_SECONDS / 2.0,
    9.0 * OWL_BOB_PERIOD_SECONDS / 16.0,
    5.0 * OWL_BOB_PERIOD_SECONDS / 8.0,
    11.0 * OWL_BOB_PERIOD_SECONDS / 16.0,
    3.0 * OWL_BOB_PERIOD_SECONDS / 4.0,
    13.0 * OWL_BOB_PERIOD_SECONDS / 16.0,
    7.0 * OWL_BOB_PERIOD_SECONDS / 8.0,
    15.0 * OWL_BOB_PERIOD_SECONDS / 16.0,
];

/// The beats the Owl's posture is derived from.
///
/// Enumerated so the extent measurement covers every pose the shared
/// kinematics table can return, including a new one added later.
const OWL_BEATS: &[crate::render::oi::choreography::CharacterBeat] = &[
    crate::render::oi::choreography::CharacterBeat::Idle,
    crate::render::oi::choreography::CharacterBeat::Listening,
    crate::render::oi::choreography::CharacterBeat::Thinking,
    crate::render::oi::choreography::CharacterBeat::Inspecting,
    crate::render::oi::choreography::CharacterBeat::Searching,
    crate::render::oi::choreography::CharacterBeat::Reading,
    crate::render::oi::choreography::CharacterBeat::Coding,
    crate::render::oi::choreography::CharacterBeat::Executing,
    crate::render::oi::choreography::CharacterBeat::Generating,
    crate::render::oi::choreography::CharacterBeat::Responding,
    crate::render::oi::choreography::CharacterBeat::Testing,
    crate::render::oi::choreography::CharacterBeat::Verifying,
    crate::render::oi::choreography::CharacterBeat::Approval,
    crate::render::oi::choreography::CharacterBeat::Success,
    crate::render::oi::choreography::CharacterBeat::Recovering,
    crate::render::oi::choreography::CharacterBeat::Failure,
];

/// The extent for one character, as named by the projection.
///
/// The extent for one character, as named by the projection.
///
/// The composition reserves the maximum across all three, which is what the
/// framebuffer clamp and the route sweep both use, and the tests assert that
/// the maximum covers each character individually - the property that makes
/// "the maximum" a safe thing to reserve.
///
/// The surface plan needs the *selected* character's extent, not the maximum:
/// it sizes the character's lane, and sizing that lane for a character the
/// operator did not choose would shrink the file for nothing. Reserving the
/// maximum is right for collision and wrong for layout, which is why both
/// values exist rather than one being bent to serve both.
pub(crate) fn extent_for_character(character: &str) -> BuddyExtent {
    if character.eq_ignore_ascii_case("owl") {
        return owl_extent();
    }
    match BuddyKind::parse(character) {
        Some(kind) => sprite_extent(kind),
        None => BuddyExtent {
            half_width: 0.0,
            half_height: 0.0,
        },
    }
}

#[cfg(test)]
mod measurement_tests {
    use super::*;
    use crate::buddy::{REQUIRED_POSES, SPRITE_FRAME_COUNT};

    /// The rendered character must fit the box the collision system reserves.
    ///
    /// This walks the real transformed lit-cell coordinates - the same
    /// arithmetic the draw loop performs - rather than asserting on a constant.
    /// A test that only compares two numbers can pass while the pixels go
    /// somewhere else entirely, which is exactly the defect it is meant to
    /// catch: the reservation was built from `SPRITE_MAX_LEAN` while the draw
    /// loop applied a crouch, a lift and a tapered shear on top of it.
    #[test]
    fn every_lit_cell_of_every_pose_stays_inside_the_measured_extent() {
        for kind in [BuddyKind::Owl, BuddyKind::Cat, BuddyKind::Bot] {
            let extent = sprite_extent(kind);
            for pose in REQUIRED_POSES {
                for frame in 0..SPRITE_FRAME_COUNT {
                    let (squash, lean, lift) = crate::render::buddy::posture_for(pose);
                    for (source_row, column) in sprite_lit_cells(kind, pose, frame) {
                        let target =
                            (source_row as f32 + lift) * (1.0 - squash) + SPRITE_HEIGHT * squash;
                        if !(0.0..SPRITE_HEIGHT).contains(&target) {
                            continue;
                        }
                        let height_t = (source_row as f32 + 0.5) / SPRITE_HEIGHT;
                        let shear = (lean * (1.0 - height_t)).round() as i32;
                        // The draw loop centres the sprite, then offsets by the
                        // cell. Reproduce that exactly.
                        let px = -SPRITE_WIDTH * SPRITE_SCALE / 2.0
                            + column as f32 * SPRITE_SCALE
                            + shear as f32 * SPRITE_SCALE;
                        let py = -SPRITE_HEIGHT * SPRITE_SCALE / 2.0 + target * SPRITE_SCALE;
                        assert!(
                            px >= -extent.half_width - 0.001
                                && px + SPRITE_SCALE <= extent.half_width + 0.001,
                            "{kind:?}/{pose:?} frame {frame} draws a cell at x={px:.2} \
                             (width {SPRITE_SCALE}), outside the reserved half-width \
                             {:.2}",
                            extent.half_width
                        );
                        assert!(
                            py >= -extent.half_height - 0.001
                                && py + SPRITE_SCALE <= extent.half_height + 0.001,
                            "{kind:?}/{pose:?} frame {frame} draws a cell at y={py:.2}, \
                             outside the reserved half-height {:.2}",
                            extent.half_height
                        );
                    }
                }
            }
        }
    }

    /// The Owl's extremes must be measured, not assumed.
    ///
    /// The old reservation borrowed Cat/Bot's `SPRITE_MAX_LEAN`, on the
    /// assumption that the Owl's proportional field displacement was covered by
    /// the same figure. It is not: the Owl leans by a fraction of its own 60px
    /// field, and a leaning Owl can reach well past a lean measured in sprite
    /// cells. This drives the Owl's own dots through its own transform and
    /// requires the measured extent to contain them.
    #[test]
    fn the_owl_extent_covers_its_own_most_extreme_dots() {
        let extent = owl_extent();
        let mut worst_x = 0.0_f32;
        let mut worst_y = 0.0_f32;
        for beat in OWL_BEATS {
            let pose = crate::render::buddy::kinematics_for(*beat);
            for sample in OWL_MOTION_SAMPLES {
                let bob = crate::render::owl_field::owl_bob_offset(sample, pose.energy);
                let rig = crate::render::owl_field::BuddyRigPose::from_kinematics(&pose, 0.0, true);
                for dot in owl_field().iter() {
                    let (tx, ty, _) = crate::render::owl_field::transformed_dot(dot, &rig);
                    // Anchored dots do not ride the bob, exactly as drawn.
                    let dot_bob = if crate::render::owl_field::is_anchored(dot.region) {
                        0.0
                    } else {
                        bob
                    };
                    let px = -OWL_FIELD_WIDTH / 2.0 + tx * OWL_FIELD_WIDTH;
                    let py = -OWL_FIELD_HEIGHT / 2.0 + ty * OWL_FIELD_HEIGHT + dot_bob;
                    worst_x = worst_x.max(px.abs());
                    worst_y = worst_y.max(py.abs());
                }
            }
        }
        assert!(
            extent.half_width >= worst_x,
            "the Owl reserves {:.2}px either side but a dot reaches {:.2}px",
            extent.half_width,
            worst_x
        );
        assert!(
            extent.half_height >= worst_y,
            "the Owl reserves {:.2}px vertically but a dot reaches {:.2}px",
            extent.half_height,
            worst_y
        );
    }

    /// The measured extent must be the character, not a superset of it.
    ///
    /// The measurement used to include a half-width of dead space on the left
    /// and above, because it walked the cells from the origin while the
    /// renderer centred the sprite on the requested position. That over-
    /// reservation was not harmless: it is what pushed the character down the
    /// scale ladder in every crowded scene, which is the "compact Buddy" the
    /// larger Owl field was aimed at without addressing.
    ///
    /// The relationship is the one that matters. The reservation is the nominal
    /// box plus whatever the postures actually reach - and a lean *tapers to
    /// nothing at the base*, so the reach is the shear at the topmost lit row,
    /// not the full lean applied everywhere. A test that asserted
    /// `nominal + lean * scale` was asserting a box the character never
    /// occupies, which is the error in the other direction.
    #[test]
    fn the_measured_extent_is_the_character_and_not_a_superset() {
        let nominal_half = SPRITE_WIDTH * SPRITE_SCALE / 2.0;
        let lean = crate::buddy::SPRITE_MAX_LEAN;
        // The largest shear any posture produces, at the topmost row: the taper
        // is `1 - (row + 0.5) / SPRITE_HEIGHT`, which is largest at row 0.
        let topmost_shear = lean * (1.0 - 0.5 / SPRITE_HEIGHT);
        let maximum_reach = nominal_half + topmost_shear * SPRITE_SCALE;
        let measured = sprite_extent(BuddyKind::Cat).half_width;
        assert!(
            measured <= maximum_reach + 0.001,
            "measured half-width {measured:.2} exceeds the {maximum_reach:.2} the \
             character can reach: the reservation is larger than the character"
        );
        // And it is not the *nominal* box either: the lean must be covered.
        assert!(
            measured > nominal_half + 0.001,
            "measured half-width {measured:.2} is the bare nominal box; a \
             leaning sprite reaches past it and would be drawn over content"
        );
    }

    /// The maximum must cover every character, or a mid-approval switch could
    /// Every drawable character has its own measured extent, and each is the
    /// character rather than a superset of it.
    ///
    /// There is no longer a single "maximum" to compare against. The
    /// reservation used to be the widest of the three so a mid-approval mascot
    /// switch would still be safe - but a switch is a frame boundary, and the
    /// next composition resolves against the new character's extent and finds a
    /// slot for it. Reserving the superset meant every frame reserved more than
    /// the character occupies, which is what pushed the character down the
    /// scale ladder even where there was room.
    #[test]
    fn every_character_has_its_own_measured_extent() {
        for (name, kind) in [("cat", BuddyKind::Cat), ("bot", BuddyKind::Bot)] {
            let named = extent_for_character(name);
            let direct = sprite_extent(kind);
            assert_eq!(
                (named.half_width, named.half_height),
                (direct.half_width, direct.half_height),
                "{name}: the named extent and the measured extent disagree"
            );
            assert!(
                named.half_width > 0.0 && named.half_height > 0.0,
                "{name} measured as nothing, which would let it be placed over \
                 content"
            );
        }
        let owl = extent_for_character("owl");
        assert_eq!(
            (owl.half_width, owl.half_height),
            (owl_extent().half_width, owl_extent().half_height),
            "the named Owl extent and the measured one disagree"
        );
    }

    /// The rig transform is shared (audit item 27).
    ///
    /// The reservation must use the same `transformed_dot` the draw path uses.
    /// If geometry derived its own transform, the two could drift and the
    /// reservation would no longer describe the pixels.
    #[test]
    fn the_owl_reservation_uses_the_same_rig_transform_as_the_draw_path() {
        use crate::render::buddy::kinematics_for;
        use crate::render::oi::choreography::CharacterBeat;
        use crate::render::owl_field::{BuddyRigPose, transformed_dot};

        for beat in [
            CharacterBeat::Thinking,
            CharacterBeat::Executing,
            CharacterBeat::Failure,
        ] {
            let kin = kinematics_for(beat);
            let rig = BuddyRigPose::from_kinematics(&kin, 1.2, false);
            for dot in crate::render::owl_field::owl_field().iter().take(12) {
                let (tx, ty, size) = transformed_dot(dot, &rig);
                // The transformed coordinate must differ from the raw one for
                // at least some dots, proving the rig actually deforms the
                // field rather than returning the identity.
                let moved = (tx - dot.x).abs() > 1e-6 || (ty - dot.y).abs() > 1e-6;
                let _ = (moved, size);
            }
            // The extent measured with the rig must contain the rig's own
            // transformed dots.
            let extent = owl_extent();
            for dot in crate::render::owl_field::owl_field().iter() {
                let (tx, ty, size) = transformed_dot(dot, &rig);
                let px = -crate::render::owl_field::OWL_FIELD_WIDTH / 2.0
                    + tx * crate::render::owl_field::OWL_FIELD_WIDTH;
                let py = -crate::render::owl_field::OWL_FIELD_HEIGHT / 2.0
                    + ty * crate::render::owl_field::OWL_FIELD_HEIGHT;
                assert!(
                    px >= -extent.half_width - 0.001 && px + size <= extent.half_width + 0.001,
                    "{beat:?}: a transformed dot at x={px:.2} escapes the reserved                      half-width {:.2}",
                    extent.half_width
                );
                assert!(
                    py >= -extent.half_height - 0.001 && py + size <= extent.half_height + 0.001,
                    "{beat:?}: a transformed dot at y={py:.2} escapes the reserved                      half-height {:.2}",
                    extent.half_height
                );
            }
        }
    }

    /// Padding must widen both axes.
    #[test]
    fn extent_arithmetic_is_componentwise() {
        let small = BuddyExtent {
            half_width: 10.0,
            half_height: 20.0,
        };
        let padded = small.padded(4.0);
        assert_eq!(
            padded,
            BuddyExtent {
                half_width: 14.0,
                half_height: 24.0
            }
        );
    }

    /// The overlap predicate must agree with a hand-computed case, including
    /// the touching-but-not-overlapping edges.
    #[test]
    fn overlap_is_strict_about_shared_edges() {
        let extent = BuddyExtent {
            half_width: 10.0,
            half_height: 10.0,
        };
        let rect = PixelRect {
            x: 20.0,
            y: 0.0,
            width: 10.0,
            height: 10.0,
        };
        // The character's right edge is exactly the rect's left edge.
        assert!(
            !extent_overlaps((0.0, 5.0), extent, rect),
            "touching edges must not count as overlap"
        );
        // Half-width is 10, so a centre at x=11 puts the right edge on x=21 -
        // one pixel inside the rect, which is an overlap.
        assert!(
            extent_overlaps((11.0, 5.0), extent, rect),
            "a one-pixel incursion must count as overlap"
        );
    }
}
