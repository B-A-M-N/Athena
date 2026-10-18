//! Where the character can stand, given what the frame contains.
//!
//! # Why this is its own module
//!
//! `composition.rs` measures *what* is on screen - the reserved regions, their
//! classes, the frame's density. This module answers a different question:
//! *given* those regions, where is a slot the character may occupy?
//!
//! The two were in one file because the second used to be a bare coordinate
//! the first handed back. Then the second grew a candidate sweep, a scale
//! ladder, a distance ordering and a lane preference - a self-contained
//! algorithm over a region list, with its own geometry, and nothing to do with
//! measuring reservations.
//!
//! # The contract
//!
//! Three outcomes, and only three:
//!
//! 1. a slot clear of everything - `Full`;
//! 2. a slot clear of every consequential region, overlapping only ambient
//!    staging - `Compact`, and the scene quiets the character accordingly;
//! 3. no such slot exists - `NoRoom`, and the caller adapts.
//!
//! There is no fourth outcome that returns a position without establishing it
//! is legal. A previous fallback initialised a `best` position, scanned for
//! something better, and returned `best` whether or not the scan had improved
//! on it - so in a crowded failure scene the initialised position sat on the
//! readout and the character covered the diagnostic it was meant to accompany.

use super::SCENE_HEIGHT;
use super::composition::{BuddyPlacement, ReservedRegion};
use super::geometry::{BuddyExtent, extent_overlaps};
use super::layout::SceneLayout;

/// The scale tiers the character may be placed at.
///
/// # The floor is a legibility limit, not a preference
///
/// The ladder used to descend to 0.36. The Owl is a procedural dot field,
/// and a dot smaller than one logical pixel cannot be drawn, so the size was
/// floored while the positions kept shrinking: at 0.36 the field measured
/// 43% separable, meaning more than half its dots were drawing into cells
/// other dots had already claimed. That is not a smaller character, it is a
/// blob - and it is the "compact blob" a larger field and a finer ladder were
/// both aimed at without addressing.
///
/// The floor is now the scale below which the dot lattice stops reading,
/// computed in `render::owl_lod` from the dot pitch and the density the figure
/// may be thinned to. Below it the answer is `NoRoom` or another slot, which
/// is a real answer; a blob is not.
///
/// The steps are not evenly spaced. A small character is still a character as
/// long as its silhouette and its matrix construction read, so the tail of the
/// ladder is fine-grained where the visual cost of shrinking is highest.
///
/// The floor is `MIN_DOT_PITCH / OWL_SAMPLE_STEP * sqrt(MIN_DENSITY)`, which
/// is 0.64807. The lowest tier is quoted a hair above it rather than at it, so
/// the ladder does not sit on a boundary the check would reject on the last
/// bit of a float.
const SCALES: [f32; 4] = [1.0, 0.86, 0.74, 0.66];

pub(crate) fn buddy_placement(
    layout: &SceneLayout,
    regions: &[ReservedRegion],
    lane: &athena_terminal::PixelRect,
    character: &super::geometry::BuddyExtent,
    minimum_scale: f32,
) -> BuddyPlacement {
    // The character actually being placed this frame, not the widest of the
    // three. Reserving the maximum was a hedge against a mascot switch, and a
    // mascot switch is a frame boundary: the next composition resolves against
    // the new character and finds a slot for it. Reserving the superset meant
    // the reservation was larger than the character in every direction on
    // every frame, which is space the character was never going to use.
    let full = *character;
    let stage = layout.stage;

    // The candidate region spans the scene body, not the world stage. The stage
    // is cropped vertically to yield to the attention rail, leaving it 124px
    // tall - shorter than the character, which measures 145px. Searching only
    // the stage would report `NoRoom` in every approval scene and the character
    // would vanish from exactly the scenes where the operator most needs her.
    let body_top = stage.y;
    // Where the character stands on the plane, measured rather than chosen.
    //
    // At 0.90 of the stage it stood on the plane's near edge - feet at 93% down
    // the scene, against DAGOAL's 67% - which read as foreground furniture
    // rather than a figure in the middle distance. This is a preference: each
    // scale clamps it into its own vertical range.
    const LANE_DEPTH: f32 = 0.62;
    let preferred_y = stage.y + stage.height * LANE_DEPTH;
    // The leftmost legal column, which must clear the telemetry readout. The
    // readout is a fixed region, so the edge a character must stay right of
    // shrinks as the character does.
    let telemetry_right = layout.telemetry.right();

    // A slot is legal when it displaces nothing consequential. Only ambient
    // staging may be overlapped, and only as a tiebreak of last resort.
    let legal_at = |slot: (f32, f32), extent: BuddyExtent| {
        !regions
            .iter()
            .filter(|region| !region.priority.is_displaceable())
            .any(|region| extent_overlaps(slot, extent, region.rect))
    };
    let ambient_cost = |slot: (f32, f32), extent: BuddyExtent| {
        regions
            .iter()
            .filter(|region| region.priority.is_displaceable())
            .filter(|region| extent_overlaps(slot, extent, region.rect))
            .count()
    };

    // Shrink steps, largest first. The character yields before the content does.
    //
    // Each step is tried against the whole candidate set before the next, so a
    // smaller character is only chosen when a full-size one genuinely has
    // nowhere legal to stand - not merely because the first slot examined
    // happened to be blocked.
    //
    // The ladder descends further than it used to, and that is the point. It
    // stopped at 0.54, which made a shrunken character the *only* shrunken
    // character available in every crowded scene - so the crowded case and the
    // "there is no real content" case rendered identically, and an idle scene
    // with nothing to reserve still produced the compact thing. With more
    // rungs, a scene with a little contention gets a slightly smaller
    // character and a scene with none gets the full one.
    //
    // The steps are not evenly spaced. A small character is still a character
    // as long as its silhouette and its matrix construction read, so the tail
    // of the ladder is fine-grained where the visual cost of shrinking is
    // highest, and coarse where the cost is low.
    //
    // And only the tiers the dot-matrix character's lattice can carry are
    // offered at all. It is limited by separation, not by preference: below a
    // scale its dots stop reading as separate cells and the figure becomes a
    // blob. A tier the character cannot occupy is not a smaller character, it
    // is a broken one, and offering it is how the blob got there. The floor is
    // computed in `render::owl_lod`; the assertion that the ladder respects it
    // is `every_offered_tier_is_presentable`, so the two cannot drift apart.
    //
    // The limit is the *dot-matrix* species' alone. A sprite mask has no
    // separation to lose - it is a mask at any size - so gating the ladder on
    // the Owl's limit pushed Cat and Bot into `NoRoom` in scenes they had
    // always fitted into, which is a regression dressed as a safety rule.
    // The composition reserves for the widest character, so the question at
    // each tier is whether *that* species can be drawn; the rule therefore
    // applies per species rather than to the ladder as a whole.
    for scale in SCALES {
        if scale < minimum_scale {
            // The presence's preferred range does not include this scale. The
            // character yields through choreography, not by becoming smaller
            // than the presence allows (audit item 25).
            continue;
        }
        if scale < 1.0 && !crate::render::owl_lod::is_presentable_scale(scale) {
            // The dot-matrix character cannot be drawn this small. The sprites
            // can, so the tier is still offered - and the dot-matrix figure
            // simply does not use it, because its own draw path picks a level
            // of detail and this is the scale it would have to work at.
            continue;
        }
        let extent = full.scaled(scale);
        // Every bound is derived from *this* scale. Deriving the horizontal
        // bounds once at full size and reusing them for a smaller character put
        // the compact character past the right edge of the frame, and its
        // leftmost candidates still clear of the readout by a full-size margin -
        // two ways for the sweep to propose a position the clamp then had to
        // undo, which is how an illegal position reached the framebuffer.
        let telemetry_edge = telemetry_right + extent.half_width;
        // Rounded inward to whole pixels, so a full-size character at the right
        // edge cannot land a fraction of a pixel off-frame. `right_edge` was
        // `SCENE_WIDTH - half_width` exactly, and 325.0 + 59.4 is 384.4: the
        // character was clipped by the frame's own edge in the idle scene, which
        // is the one scene with no competing content to explain it.
        // The right bound is the *safe area's* right edge, not the scene's.
        //
        // The composition used `SCENE_WIDTH - half_width` (384) while the
        // framebuffer clamps against `safe_area.unobscured_right` (376). The
        // composition therefore placed the character up to 8px further right
        // than the renderer will actually draw it, and the clamp silently moved
        // it back - to a position the composition had never checked. In an
        // approval scene that meant the character was drawn 1px into the card's
        // top edge, clipping its foot, because the verified position and the
        // drawn position were not the same position.
        //
        // One bound, used by both, is the whole fix: the composition must place
        // the character where it can actually be drawn.
        let safe_right = layout.safe_right;
        let right_edge = (safe_right - extent.half_width).floor().max(telemetry_edge);
        let top = (body_top + extent.half_height).min(SCENE_HEIGHT - extent.half_height);
        let bottom = (SCENE_HEIGHT - extent.half_height).max(top);
        // A finer sweep than the old stride, so a legal slot is found whenever
        // one exists rather than only when the stride lands in a gap.
        let stride = (extent.half_width * 2.0 * 0.45).max(6.0);
        const BANDS: usize = 14;
        let mut candidates: Vec<(f32, f32)> = Vec::new();
        for band in 0..BANDS {
            let fraction = band as f32 / (BANDS - 1) as f32;
            let y = (top + (bottom - top) * fraction).round();
            let mut x = right_edge;
            while x > telemetry_edge {
                candidates.push((x, y));
                x -= stride;
            }
        }
        // The resting lane is always a candidate, at whatever scale is in play.
        let lane_y = preferred_y.clamp(top, bottom);
        let center_x = ((telemetry_edge + right_edge) * 0.5).round();
        candidates.push((center_x, lane_y.round()));
        candidates.push((right_edge, lane_y.round()));
        // Ordered by distance from the open viewport center, so Buddy sits
        // prominently in the middle of the available stage lane rather than
        // being shoved against the far bezel.
        candidates.sort_by(|a, b| {
            (a.0 - center_x)
                .abs()
                .partial_cmp(&(b.0 - center_x).abs())
                .unwrap_or(std::cmp::Ordering::Equal)
                .then_with(|| {
                    (a.1 - lane_y)
                        .abs()
                        .partial_cmp(&(b.1 - lane_y).abs())
                        .unwrap_or(std::cmp::Ordering::Equal)
                })
        });
        candidates.dedup_by(|a, b| (a.0 - b.0).abs() < 0.5 && (a.1 - b.1).abs() < 0.5);

        // Prefer a slot that displaces nothing at all, and among those prefer
        // the one the frame's plan set aside for the character.
        //
        // The lane is the plan's answer to "where should the character be when
        // the content does not need the whole stage". Without it in the search,
        // the lane was computed and reserved and then ignored: the character
        // landed wherever the distance-from-the-corner tiebreak happened to
        // put it, which is the corner - the "compact blob in the corner" that
        // the wider field and the finer scale ladder were both aimed at without
        // addressing.
        let in_lane = |slot: (f32, f32)| -> bool {
            lane.width > 1.0
                && lane.height > 1.0
                && slot.0 >= lane.x - 1.0
                && slot.0 <= lane.right() + 1.0
                && slot.1 >= lane.y - 1.0
                && slot.1 <= lane.bottom() + 1.0
        };
        let legal = |slot: (f32, f32)| legal_at(slot, extent);
        let clean = |slot: (f32, f32)| legal(slot) && ambient_cost(slot, extent) == 0;
        if let Some((x, y)) = candidates
            .iter()
            .copied()
            .find(|slot| in_lane(*slot) && clean(*slot))
            .or_else(|| candidates.iter().copied().find(|slot| clean(*slot)))
        {
            let centre = (x.round(), y.round());
            return if scale >= 1.0 {
                BuddyPlacement::Full { centre, scale: 1.0 }
            } else {
                BuddyPlacement::Compact {
                    centre,
                    scale,
                    ambient_overlaps: 0,
                }
            };
        }
        // Otherwise the least-bad legal slot: clear of everything consequential,
        // covering as little ambient staging as possible. The character is
        // standing *in* the computational world, so covering a world node it is
        // itself part of hides nothing the operator must read.
        let mut best: Option<(usize, (f32, f32))> = None;
        for slot in &candidates {
            if !legal_at(*slot, extent) {
                continue;
            }
            let cost = ambient_cost(*slot, extent);
            if best.is_none_or(|(best_cost, _)| cost < best_cost) {
                best = Some((cost, *slot));
            }
        }
        if let Some((ambient_overlaps, (x, y))) = best {
            let centre = (x.round(), y.round());
            return if scale >= 1.0 {
                BuddyPlacement::Full { centre, scale: 1.0 }
            } else {
                BuddyPlacement::Compact {
                    centre,
                    scale,
                    ambient_overlaps,
                }
            };
        }
    }
    // No legal position at any size. Reported as such rather than papered over
    // with an unchecked coordinate.
    BuddyPlacement::NoRoom
}
