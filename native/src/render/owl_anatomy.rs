//! The Owl's authored point field: a high-detail horned owl on its branch.
//!
//! # What this module is
//!
//! The anatomical authoring layer for Athena's point-cloud character. The
//! field is generated analytically, once, into a static list of phosphor
//! points. Every dot knows its anatomical region, which is what the rig in
//! `owl_field.rs` binds to: a wing movement moves the wing's feather
//! structures coherently because the dots *are* the wing's feather
//! structures, not noise inside a mask.
//!
//! # The reconstruction approach
//!
//! The character reference is a single frontal image, so the field is a
//! layered 2.5D reconstruction: each anatomical region is authored in mask
//! geometry with its own density, orientation and brightness vocabulary, and
//! the rig applies per-region transforms (head tilt and yaw, wing settle,
//! tail sway, breathing, blinking) while the feet, talons and branch stay
//! anchored. Hidden-side anatomy is never fabricated; motion that would
//! require it is constrained to what the frontal layers can carry.
//!
//! # Regional structure
//!
//! The distribution is deliberately non-uniform, matching the reference:
//!
//! - Facial disks: concentric rings plus short radial feather strokes.
//! - Chest: scalloped feather rows, overlapping like scales.
//! - Wings: directional dash rows following the folded feather direction,
//!   with elongated primaries at the lower edge.
//! - Eyes: sharply defined concentric geometry - bright outer ring, iris
//!   ring, dark pupil, specular highlights.
//! - Ear tufts: swept horn-like strokes rising off the head's corners.
//! - Talons: individual toes with curved hooks gripping the branch.
//! - Branch: irregular wood edges, sparse interior, knots and twigs.

use std::sync::OnceLock;

/// The authored mask's extent, in mask units. Dots are authored in this
/// coordinate system and normalised to [0, 1] per axis on read.
///
/// 160x144: the perched figure (owl plus its branch) is slightly wider than
/// tall, as the reference is, while the owl's body alone remains taller than
/// wide.
pub(crate) const MASK_WIDTH: usize = 160;
pub(crate) const MASK_HEIGHT: usize = 144;

/// The regions the Owl's point field is built from.
///
/// This is the reference character's actual anatomy: swept ear tufts,
/// layered brows, concentric-ring eyes set in facial disks, a small central
/// beak, a rounded head shell, a densely feathered chest, folded layered
/// wings, a short tail, toes with talons, and the branch the owl grips.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum OwlRegion {
    /// Head outline, crown highlight and sparse interior dither.
    HeadShell,
    /// The swept horn-like feather tufts at the head's upper corners.
    EarTuft,
    /// Layered brow feathers above the eyes, angled down toward the centre.
    Brow,
    /// The two facial disks: concentric rings and radial feather strokes.
    FacialDisk,
    /// Eye rings and specular highlights (bright).
    Eye,
    /// The dark pupil centres (deliberately dim, so the eyes read as eyes).
    Pupil,
    /// The small central beak.
    Beak,
    /// Chest and belly: scalloped feather rows and sparse fill.
    Chest,
    /// Folded wings: edge silhouette, directional feather rows, primaries.
    WingLeft,
    /// Folded wings: edge silhouette, directional feather rows, primaries.
    WingRight,
    /// The short fanned tail between the legs.
    Tail,
    /// Legs and toes draped over the branch.
    Foot,
    /// The curved talon hooks at the toe tips.
    Talon,
    /// The supporting branch: edges, interior, knots and twigs.
    Branch,
}

#[derive(Clone, Copy, Debug)]
pub(crate) struct OwlDot {
    pub x: f32,
    pub y: f32,
    pub size: f32,
    pub phase: f32,
    pub region: OwlRegion,
}

pub(crate) fn hash_dot(x: u32, y: u32, seed: u32) -> f32 {
    let mut n = x
        .wrapping_mul(374_761_393)
        .wrapping_add(y.wrapping_mul(668_265_263))
        .wrapping_add(seed.wrapping_mul(1_442_695_041));
    n ^= n >> 13;
    n = n.wrapping_mul(1_274_126_177);
    n ^= n >> 16;
    n as f32 / u32::MAX as f32
}

/// The integer mask pixel behind a normalised field coordinate.
///
/// LOD needs an exact lattice. Quantising the float produced coordinates that
/// changed with rounding, so the same dot could survive at one call site and
/// disappear at another. Both the draw path and the LOD test use this one
/// conversion.
pub(crate) fn mask_pixel(normalised: f32, extent: usize) -> usize {
    ((normalised.clamp(0.0, 1.0) * (extent as f32 - 1.0)).round()) as usize
}

/// Add one phosphor point to the field.
fn push_dot(dots: &mut Vec<OwlDot>, x: f32, y: f32, size: f32, region: OwlRegion, seed: u32) {
    dots.push(OwlDot {
        x: (x / MASK_WIDTH as f32).clamp(0.0, 1.0),
        y: (y / MASK_HEIGHT as f32).clamp(0.0, 1.0),
        size,
        phase: hash_dot(x.max(0.0) as u32, y.max(0.0) as u32, seed) * std::f32::consts::TAU,
        region,
    });
}

/// Sample an ellipse *stroke* directly into phosphor points.
#[allow(clippy::too_many_arguments)]
fn ellipse_stroke_points(
    dots: &mut Vec<OwlDot>,
    cx: f32,
    cy: f32,
    rx: f32,
    ry: f32,
    from_deg: f32,
    to_deg: f32,
    count: usize,
    size: f32,
    region: OwlRegion,
    seed: u32,
) {
    let from = from_deg.to_radians();
    let to = to_deg.to_radians();
    for step in 0..count {
        let t = if count == 1 {
            0.0
        } else {
            step as f32 / (count - 1) as f32
        };
        let angle = from + (to - from) * t;
        let jitter = (hash_dot(step as u32 + 7, seed, 31) - 0.5) * 1.0;
        let x = cx + (rx + jitter) * angle.cos();
        let y = cy + (ry + jitter) * angle.sin();
        push_dot(dots, x, y, size, region, seed);
    }
}

/// Sample a sparse interior dither across an ellipse.
///
/// The lattice walks ±ry rows and, within each row, only the columns inside
/// the ellipse's half-width at that height. (The previous form walked twice
/// that many columns, spraying the "interior" dither across the full mask.)
#[allow(clippy::too_many_arguments)]
fn ellipse_fill_points(
    dots: &mut Vec<OwlDot>,
    cx: f32,
    cy: f32,
    rx: f32,
    ry: f32,
    pitch: f32,
    keep: f32,
    size: f32,
    region: OwlRegion,
    seed: u32,
) {
    let mut index = 0;
    let rows = (ry / pitch).ceil() as i32;
    for row in -rows..=rows {
        let y = cy + row as f32 * pitch;
        let dy = (y - cy) / ry;
        if dy.abs() >= 1.0 {
            continue;
        }
        let half_width = rx * (1.0 - dy * dy).sqrt();
        let columns = (half_width / pitch).floor() as i32;
        for column in -columns..=columns {
            let x = cx + column as f32 * pitch;
            if hash_dot(index as u32, seed, 97) > keep {
                index += 1;
                continue;
            }
            push_dot(dots, x, y, size, region, seed + 1);
            index += 1;
        }
    }
}

/// Sample a curve/line into points.
#[allow(clippy::too_many_arguments)]
fn line_points(
    dots: &mut Vec<OwlDot>,
    x1: f32,
    y1: f32,
    x2: f32,
    y2: f32,
    count: usize,
    size: f32,
    region: OwlRegion,
    seed: u32,
) {
    for step in 0..count {
        let t = if count == 1 {
            0.0
        } else {
            step as f32 / (count - 1) as f32
        };
        let jitter = (hash_dot(step as u32 + 13, seed, 41) - 0.5) * 0.7;
        let x = x1 + (x2 - x1) * t + jitter;
        let y = y1 + (y2 - y1) * t + jitter;
        push_dot(dots, x, y, size, region, seed);
    }
}

/// Sample a polyline (a sequence of segments) at a fixed pitch.
///
/// Long strokes authored as one `line_points` call distribute their dots
/// evenly along the segment but bunch at the joints of a multi-segment path;
/// walking the path at a constant pitch keeps the density uniform around
/// corners, which is what wood edges and tuft sweeps need.
#[allow(clippy::too_many_arguments)]
fn polyline_points(
    dots: &mut Vec<OwlDot>,
    points: &[(f32, f32)],
    pitch: f32,
    size: f32,
    region: OwlRegion,
    seed: u32,
) {
    let mut step = 0usize;
    for segment in points.windows(2) {
        let (x1, y1) = segment[0];
        let (x2, y2) = segment[1];
        let length = ((x2 - x1).powi(2) + (y2 - y1).powi(2)).sqrt();
        let count = ((length / pitch).round() as usize).max(1);
        for i in 0..count {
            let t = i as f32 / count as f32;
            let jitter = (hash_dot(step as u32 + 29, seed, 53) - 0.5) * 0.6;
            let x = x1 + (x2 - x1) * t + jitter;
            let y = y1 + (y2 - y1) * t + jitter;
            push_dot(dots, x, y, size, region, seed);
            step += 1;
        }
    }
}

/// Short radial strokes between two radii, for the facial disks' feathering.
#[allow(clippy::too_many_arguments)]
fn radial_strokes(
    dots: &mut Vec<OwlDot>,
    cx: f32,
    cy: f32,
    inner: f32,
    outer: f32,
    spokes: usize,
    per_spoke: usize,
    size: f32,
    region: OwlRegion,
    seed: u32,
) {
    for spoke in 0..spokes {
        let angle = spoke as f32 / spokes as f32 * std::f32::consts::TAU;
        for i in 0..per_spoke {
            let t = (i as f32 + 0.5) / per_spoke as f32;
            let r = inner + (outer - inner) * t;
            let jitter = (hash_dot(spoke as u32 + 3, i as u32, seed) - 0.5) * 0.5;
            push_dot(
                dots,
                cx + (r + jitter) * angle.cos(),
                cy + (r + jitter) * angle.sin(),
                size,
                region,
                seed,
            );
        }
    }
}

/// One row of scalloped chest feathers: small arcs bulging downward,
/// overlapping like scales across the row's width.
#[allow(clippy::too_many_arguments)]
fn scallop_row(
    dots: &mut Vec<OwlDot>,
    cx: f32,
    y: f32,
    half_width: f32,
    radius: f32,
    size: f32,
    region: OwlRegion,
    seed: u32,
) {
    if half_width <= radius {
        return;
    }
    let spacing = radius * 1.9;
    let count = ((half_width * 2.0) / spacing).floor() as usize;
    for i in 0..count {
        let sx = cx - half_width + spacing * (i as f32 + 0.5);
        // An arc from 20deg to 160deg bulges downward in screen coordinates,
        // which is the visible lower edge of one overlapping feather.
        ellipse_stroke_points(
            dots,
            sx,
            y,
            radius,
            radius * 0.82,
            20.0,
            160.0,
            5,
            size,
            region,
            seed + i as u32,
        );
    }
}

/// A row of short dashes following a wing's feather direction.
///
/// Each dash is angled from `from` toward `to`; the row itself walks from
/// one anchor to the other, so the feathers sweep along the folded wing
/// rather than lying in a grid.
#[allow(clippy::too_many_arguments)]
fn feather_row(
    dots: &mut Vec<OwlDot>,
    from: (f32, f32),
    to: (f32, f32),
    dashes: usize,
    dash_len: f32,
    dash_angle_deg: f32,
    size: f32,
    region: OwlRegion,
    seed: u32,
) {
    let angle = dash_angle_deg.to_radians();
    for dash in 0..dashes {
        let t = (dash as f32 + 0.5) / dashes as f32;
        let bx = from.0 + (to.0 - from.0) * t;
        let by = from.1 + (to.1 - from.1) * t;
        let wobble = (hash_dot(dash as u32 + 11, seed, 67) - 0.5) * 1.1;
        let dots_in_dash = 4;
        for i in 0..dots_in_dash {
            let s = (i as f32 / (dots_in_dash - 1) as f32 - 0.5) * dash_len;
            push_dot(
                dots,
                bx + wobble + s * angle.cos(),
                by + wobble * 0.5 + s * angle.sin(),
                size,
                region,
                seed + dash as u32,
            );
        }
    }
}

/// The anatomical anchors the rig and the authoring share, in mask units.
///
/// The rig's pivots are derived from the same numbers the field is authored
/// against, so a reservation, a transform and a pixel cannot disagree about
/// where a joint is.
pub(crate) mod anchors {
    /// Head centre.
    pub(crate) const HEAD: (f32, f32) = (80.0, 30.0);
    /// The head/body junction the head tilts about.
    pub(crate) const NECK: (f32, f32) = (80.0, 56.0);
    /// Chest centre (the breathing pivot).
    pub(crate) const CHEST: (f32, f32) = (80.0, 82.0);
    /// The wing's shoulder pivots (left, right).
    pub(crate) const SHOULDER_L: (f32, f32) = (52.0, 52.0);
    pub(crate) const SHOULDER_R: (f32, f32) = (108.0, 52.0);
    /// The tail's fan pivot at the body's base.
    pub(crate) const TAIL: (f32, f32) = (80.0, 94.0);
    /// Eye centres (left, right) - also the blink pivot.
    pub(crate) const EYE_L: (f32, f32) = (65.0, 30.0);
    pub(crate) const EYE_R: (f32, f32) = (95.0, 30.0);
    /// Ear-tuft bases (left, right).
    pub(crate) const TUFT_L: (f32, f32) = (58.0, 13.0);
    pub(crate) const TUFT_R: (f32, f32) = (102.0, 13.0);
    /// The branch line the talons grip: feet and branch stay on it.
    pub(crate) const PERCH: f32 = 122.0;
}

/// The Owl's point field, generated analytically.
///
/// Authored in mask-unit geometry (160 wide by 144 tall, normalised into
/// [0,1] per axis on read). The anatomy follows the character reference: a
/// horned owl perched on a textured branch, built from regional structure
/// rather than a uniform scatter.
fn owl_dots() -> &'static Vec<OwlDot> {
    static FIELD: OnceLock<Vec<OwlDot>> = OnceLock::new();
    FIELD.get_or_init(|| {
        let mut dots = Vec::new();

        // ---------------------------------------------------------------
        // 1. The supporting branch, authored first so it sits *behind* the
        //    owl in the draw order. Two irregular edges, a sparse interior,
        //    knots, and twig stubs.
        // ---------------------------------------------------------------
        let top_edge = [(4.0, 125.0), (50.0, 121.5), (110.0, 118.5), (156.0, 114.5)];
        let bottom_edge = [(4.0, 129.0), (50.0, 125.5), (110.0, 122.5), (156.0, 118.5)];
        polyline_points(&mut dots, &top_edge, 1.45, 1.35, OwlRegion::Branch, 11);
        // A middle grain stroke between the edges, so the limb reads as a
        // solid branch and not two floating threads.
        let mid_edge = [(4.0, 127.0), (50.0, 123.5), (110.0, 120.5), (156.0, 116.5)];
        polyline_points(&mut dots, &mid_edge, 1.7, 1.05, OwlRegion::Branch, 12);
        polyline_points(&mut dots, &bottom_edge, 1.55, 1.2, OwlRegion::Branch, 13);
        // Sparse wood-grain interior between the edges.
        for i in 0..26 {
            let t = i as f32 / 25.0;
            let x = 6.0 + t * 148.0;
            let top = 125.0 + (114.5 - 125.0) * t + 0.9;
            let bottom = 129.0 + (118.5 - 129.0) * t - 0.9;
            let keep = hash_dot(i as u32, 7, 101);
            if keep > 0.55 {
                let y = top + (bottom - top) * hash_dot(i as u32, 13, 103);
                push_dot(&mut dots, x, y, 0.95, OwlRegion::Branch, 17 + i as u32);
            }
        }
        // Knots: small filled whorls.
        ellipse_fill_points(&mut dots, 96.0, 120.5, 2.6, 1.8, 1.3, 0.8, 1.0, OwlRegion::Branch, 23);
        ellipse_fill_points(&mut dots, 38.0, 123.5, 2.0, 1.5, 1.3, 0.8, 1.0, OwlRegion::Branch, 29);
        // Twigs: a left fork, a small stub, and a right shoot.
        polyline_points(&mut dots, &[(26.0, 124.0), (15.0, 113.5), (8.5, 108.5)], 1.5, 1.0, OwlRegion::Branch, 31);
        polyline_points(&mut dots, &[(24.0, 124.5), (17.0, 118.0)], 1.6, 0.95, OwlRegion::Branch, 37);
        polyline_points(&mut dots, &[(60.0, 122.5), (55.0, 113.0)], 1.6, 0.95, OwlRegion::Branch, 41);
        polyline_points(&mut dots, &[(130.0, 117.5), (144.0, 107.5), (150.0, 104.0)], 1.5, 1.0, OwlRegion::Branch, 43);
        polyline_points(&mut dots, &[(108.0, 120.0), (114.0, 128.5)], 1.7, 0.9, OwlRegion::Branch, 47);

        // ---------------------------------------------------------------
        // 2. Tail: a short fan of five feathers below the body, tips
        //    dropping toward the branch.
        // ---------------------------------------------------------------
        for (feather, angle_deg) in [-13.0_f32, -6.5, 0.0, 6.5, 13.0].iter().enumerate() {
            let angle = angle_deg.to_radians();
            let length = 28.0;
            let tip_x = anchors::TAIL.0 + length * angle.sin();
            let tip_y = anchors::TAIL.1 + length * angle.cos();
            line_points(
                &mut dots,
                anchors::TAIL.0,
                anchors::TAIL.1,
                tip_x,
                tip_y,
                13,
                1.05,
                OwlRegion::Tail,
                51 + feather as u32,
            );
            // Feather tip: a small brightening pair.
            push_dot(&mut dots, tip_x - 0.8, tip_y - 0.6, 1.15, OwlRegion::Tail, 61 + feather as u32);
            push_dot(&mut dots, tip_x + 0.8, tip_y - 0.6, 1.15, OwlRegion::Tail, 67 + feather as u32);
        }

        // ---------------------------------------------------------------
        // 3. Feet, toes and talons gripping the branch. Each foot drapes
        //    three toes over the branch's top edge, each toe ending in a
        //    curved talon hook.
        // ---------------------------------------------------------------
        for (foot, fx) in [64.0_f32, 96.0_f32].iter().enumerate() {
            let fx = *fx;
            // Leg stub from the body's base to the perch.
            line_points(&mut dots, fx + 2.0, 104.0, fx, 115.0, 6, 1.1, OwlRegion::Foot, 71 + foot as u32);
            // Three forward toes, draped over the branch.
            for (toe, (dx, tip_dx)) in [(-7.0_f32, -8.0_f32), (0.0, -1.0), (7.0, 6.0)].iter().enumerate() {
                let toe_mid = (fx + dx, anchors::PERCH - 2.0);
                let toe_tip = (fx + tip_dx, anchors::PERCH + 1.5);
                polyline_points(
                    &mut dots,
                    &[(fx, 113.0), toe_mid, toe_tip],
                    1.5,
                    1.1,
                    OwlRegion::Foot,
                    73 + (foot * 3 + toe) as u32,
                );
                // The talon: a short hook curving under the toe tip.
                ellipse_stroke_points(
                    &mut dots,
                    toe_tip.0 + 0.5,
                    toe_tip.1 - 0.5,
                    1.8,
                    1.8,
                    20.0,
                    150.0,
                    4,
                    1.15,
                    OwlRegion::Talon,
                    83 + (foot * 3 + toe) as u32,
                );
            }
        }

        // ---------------------------------------------------------------
        // 4. Body silhouette: a rounded torso the chest and wings hang on.
        // ---------------------------------------------------------------
        ellipse_stroke_points(&mut dots, 80.0, 78.0, 37.0, 38.0, 0.0, 360.0, 120, 1.25, OwlRegion::Chest, 91);
        // Belly's lower arc, restated brighter for the rounded underside.
        ellipse_stroke_points(&mut dots, 80.0, 79.0, 33.5, 34.5, 25.0, 155.0, 56, 1.15, OwlRegion::Chest, 97);

        // ---------------------------------------------------------------
        // 5. Chest: scalloped feather rows covering the torso, densest at
        //    the breast and thinning toward the shoulders.
        // ---------------------------------------------------------------
        let chest_rows = 11;
        for row in 0..chest_rows {
            let y = 58.0 + row as f32 * 4.6;
            // The row's width follows the torso ellipse at that height.
            let dy = (y - 78.0) / 38.0;
            let half = 37.0 * (1.0 - dy * dy).max(0.0).sqrt() - 4.0;
            scallop_row(&mut dots, 80.0, y, half.max(0.0), 2.7, 0.95, OwlRegion::Chest, 101 + row as u32);
        }
        // Sparse fill between the scallops so the chest reads as feathered
        // mass rather than as stacked arcs.
        ellipse_fill_points(&mut dots, 80.0, 82.0, 26.0, 30.0, 4.4, 0.26, 0.9, OwlRegion::Chest, 113);

        // ---------------------------------------------------------------
        // 6. Folded wings: a bright leading edge, directional feather rows
        //    sweeping down and inward, and long primaries at the lower edge.
        // ---------------------------------------------------------------
        for (wing, mirror) in [(OwlRegion::WingLeft, 1.0_f32), (OwlRegion::WingRight, -1.0_f32)] {
            // Mirror about the mask's vertical centre (x = 80).
            let m = |x: f32| 80.0 + (x - 80.0) * mirror;
            // Leading edge: from the shoulder, out and down to the wing tip.
            // The wing's silhouette is its brightest structure, as the
            // reference's folded-wing edges are.
            polyline_points(
                &mut dots,
                &[(m(54.0), 46.0), (m(45.0), 60.0), (m(46.5), 84.0), (m(55.0), 108.0)],
                1.4,
                1.35,
                wing,
                131,
            );
            // Covert rows: short dashes angled down-in.
            feather_row(&mut dots, (m(56.0), 54.0), (m(66.0), 66.0), 5, 4.2, 118.0 * mirror.signum(), 0.95, wing, 137);
            feather_row(&mut dots, (m(52.0), 64.0), (m(64.0), 78.0), 6, 4.4, 112.0 * mirror.signum(), 0.95, wing, 139);
            // Secondaries: longer, following the wing's sweep.
            feather_row(&mut dots, (m(50.0), 76.0), (m(62.0), 92.0), 6, 5.0, 104.0 * mirror.signum(), 1.0, wing, 149);
            // Primaries: the longest feathers, forming the wing's lower edge.
            feather_row(&mut dots, (m(50.0), 90.0), (m(58.0), 108.0), 5, 5.8, 96.0 * mirror.signum(), 1.05, wing, 151);
            line_points(&mut dots, m(52.0), 96.0, m(57.0), 110.0, 8, 1.05, wing, 157);
        }

        // ---------------------------------------------------------------
        // 7. Neck transition: a faint band where the head meets the body,
        //    giving the head its own silhouette.
        // ---------------------------------------------------------------
        ellipse_stroke_points(&mut dots, 80.0, 55.0, 24.0, 7.0, 195.0, 345.0, 22, 0.9, OwlRegion::Chest, 163);

        // ---------------------------------------------------------------
        // 8. Head: a rounded shell, a crown highlight, and sparse interior
        //    dither. Wider than tall, as the reference's head is.
        // ---------------------------------------------------------------
        ellipse_stroke_points(&mut dots, anchors::HEAD.0, anchors::HEAD.1, 35.0, 25.0, 0.0, 360.0, 112, 1.3, OwlRegion::HeadShell, 167);
        ellipse_stroke_points(&mut dots, anchors::HEAD.0, anchors::HEAD.1 - 1.5, 30.5, 20.5, 195.0, 345.0, 44, 1.1, OwlRegion::HeadShell, 173);
        ellipse_fill_points(&mut dots, anchors::HEAD.0, anchors::HEAD.1, 30.0, 20.0, 5.6, 0.26, 0.95, OwlRegion::HeadShell, 179);

        // ---------------------------------------------------------------
        // 9. Ear tufts: the swept horns. Each tuft is two converging strokes
        //    with a sparse fill, dense at the base and pointed at the tip.
        // ---------------------------------------------------------------
        // Left tuft: converging strokes broad at the base and pointed at the
        // tip, so the horn reads as a feathered tuft rather than an antenna.
        polyline_points(&mut dots, &[(58.0, 13.0), (48.5, 6.5), (41.0, 2.0)], 1.35, 1.1, OwlRegion::EarTuft, 181);
        polyline_points(&mut dots, &[(55.0, 15.5), (48.5, 10.5), (44.0, 6.5)], 1.4, 1.0, OwlRegion::EarTuft, 191);
        line_points(&mut dots, 56.5, 14.0, 46.0, 6.0, 7, 0.95, OwlRegion::EarTuft, 195);
        // Right tuft (mirrored).
        polyline_points(&mut dots, &[(102.0, 13.0), (111.5, 6.5), (119.0, 2.0)], 1.35, 1.1, OwlRegion::EarTuft, 199);
        polyline_points(&mut dots, &[(105.0, 15.5), (111.5, 10.5), (116.0, 6.5)], 1.4, 1.0, OwlRegion::EarTuft, 211);
        line_points(&mut dots, 103.5, 14.0, 114.0, 6.0, 7, 0.95, OwlRegion::EarTuft, 217);

        // ---------------------------------------------------------------
        // 10. Facial disks: two rounded disks meeting at the centre, built
        //     from concentric rings and short radial feather strokes.
        // ---------------------------------------------------------------
        for (disk, cx) in [anchors::EYE_L.0, anchors::EYE_R.0].iter().enumerate() {
            let cx = *cx;
            ellipse_stroke_points(&mut dots, cx, 31.0, 16.5, 16.0, 0.0, 360.0, 34, 1.15, OwlRegion::FacialDisk, 227 + disk as u32);
            ellipse_stroke_points(&mut dots, cx, 31.0, 13.0, 12.6, 0.0, 360.0, 26, 0.9, OwlRegion::FacialDisk, 233 + disk as u32);
            ellipse_stroke_points(&mut dots, cx, 31.0, 10.0, 9.8, 0.0, 360.0, 20, 0.9, OwlRegion::FacialDisk, 239 + disk as u32);
            radial_strokes(&mut dots, cx, 31.0, 10.5, 15.6, 12, 3, 0.9, OwlRegion::FacialDisk, 241 + disk as u32);
        }

        // ---------------------------------------------------------------
        // 11. Eyes: a bright outer ring, a dense iris ring, a dark pupil,
        //     and two specular highlights. The pupil is its own region so
        //     the draw path can keep it dark - the reference's eyes read as
        //     luminous rings around depth, not as solid discs.
        // ---------------------------------------------------------------
        for (eye, cx) in [anchors::EYE_L.0, anchors::EYE_R.0].iter().enumerate() {
            let cx = *cx;
            ellipse_stroke_points(&mut dots, cx, anchors::EYE_L.1, 8.0, 8.0, 0.0, 360.0, 24, 1.35, OwlRegion::Eye, 251 + eye as u32);
            ellipse_stroke_points(&mut dots, cx, anchors::EYE_L.1, 4.6, 4.6, 0.0, 360.0, 15, 1.25, OwlRegion::Eye, 257 + eye as u32);
            ellipse_fill_points(&mut dots, cx, anchors::EYE_L.1, 2.2, 2.2, 1.5, 0.9, 1.05, OwlRegion::Pupil, 263 + eye as u32);
            // Specular highlights: offset up-left, the field's brightest dots.
            push_dot(&mut dots, cx - 2.2, anchors::EYE_L.1 - 2.2, 1.5, OwlRegion::Eye, 271 + eye as u32);
            push_dot(&mut dots, cx + 1.6, anchors::EYE_L.1 + 1.4, 1.2, OwlRegion::Eye, 277 + eye as u32);
        }

        // ---------------------------------------------------------------
        // 12. Brows: two layered strokes above each eye, angled down toward
        //     the centre - the reference's stern, attentive expression.
        // ---------------------------------------------------------------
        polyline_points(&mut dots, &[(53.0, 18.5), (63.0, 19.5), (73.0, 23.5)], 1.35, 1.2, OwlRegion::Brow, 281);
        polyline_points(&mut dots, &[(54.5, 16.0), (63.5, 17.0), (72.0, 20.5)], 1.5, 1.0, OwlRegion::Brow, 283);
        polyline_points(&mut dots, &[(107.0, 18.5), (97.0, 19.5), (87.0, 23.5)], 1.35, 1.2, OwlRegion::Brow, 293);
        polyline_points(&mut dots, &[(105.5, 16.0), (96.5, 17.0), (88.0, 20.5)], 1.5, 1.0, OwlRegion::Brow, 307);

        // ---------------------------------------------------------------
        // 13. Beak: a small central wedge between the disks, pointing down.
        // ---------------------------------------------------------------
        polyline_points(&mut dots, &[(76.0, 42.0), (80.0, 39.5), (84.0, 42.0)], 1.2, 1.2, OwlRegion::Beak, 311);
        polyline_points(&mut dots, &[(76.0, 42.0), (79.0, 48.0), (80.0, 50.5)], 1.2, 1.15, OwlRegion::Beak, 313);
        polyline_points(&mut dots, &[(84.0, 42.0), (81.0, 48.0), (80.0, 50.5)], 1.2, 1.15, OwlRegion::Beak, 317);
        push_dot(&mut dots, 80.0, 51.5, 1.2, OwlRegion::Beak, 331);

        dots
    })
}

pub(crate) fn owl_field() -> &'static [OwlDot] {
    owl_dots()
}

#[cfg(test)]
mod anatomy_tests {
    use super::*;

    /// Every region the reference character actually has must be authored,
    /// or the reconstruction silently drops a feature.
    #[test]
    fn every_reference_region_is_present() {
        let field = owl_field();
        for region in [
            OwlRegion::HeadShell,
            OwlRegion::EarTuft,
            OwlRegion::Brow,
            OwlRegion::FacialDisk,
            OwlRegion::Eye,
            OwlRegion::Pupil,
            OwlRegion::Beak,
            OwlRegion::Chest,
            OwlRegion::WingLeft,
            OwlRegion::WingRight,
            OwlRegion::Tail,
            OwlRegion::Foot,
            OwlRegion::Talon,
            OwlRegion::Branch,
        ] {
            assert!(
                field.iter().any(|dot| dot.region == region),
                "the Owl field has no {region:?} dots"
            );
        }
    }

    /// The field must be dense enough to hold the reference's fine feather
    /// detail: thousands of points, not a coarse sprite's worth.
    #[test]
    fn the_field_is_dense_enough_for_feather_detail() {
        let count = owl_field().len();
        assert!(
            count >= 1800,
            "the Owl field has only {count} dots; the reference's feather \
             texture needs thousands of points"
        );
    }

    /// The wings are bilateral: both sides carry comparable feather mass.
    #[test]
    fn the_wings_are_bilateral() {
        let field = owl_field();
        let left = field.iter().filter(|d| d.region == OwlRegion::WingLeft).count();
        let right = field.iter().filter(|d| d.region == OwlRegion::WingRight).count();
        assert!(left >= 80, "left wing dots: {left}");
        assert!(
            (left as f32 - right as f32).abs() <= left as f32 * 0.2,
            "wings are unbalanced: {left} vs {right}"
        );
    }

    /// The talons reach the branch: the lowest talon dots sit at the perch
    /// line, so the grip is anatomically real rather than floating.
    #[test]
    fn the_talons_reach_the_branch() {
        let perch = anchors::PERCH / MASK_HEIGHT as f32;
        let lowest_talon = owl_field()
            .iter()
            .filter(|d| d.region == OwlRegion::Talon)
            .map(|d| d.y)
            .fold(f32::MIN, f32::max);
        assert!(
            (lowest_talon - perch).abs() < 0.05,
            "the lowest talon is at {lowest_talon:.3}, the perch at {perch:.3}; \
             the feet do not reach the branch"
        );
    }
}
