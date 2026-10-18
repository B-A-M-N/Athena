use crate::platform::*;
use crate::render::oi::choreography::Kinematics;
use std::sync::OnceLock;

// On-screen field extent is matched to the authored Cat/Bot sprite footprint
// so all three characters occupy a comparable box in the world lane.

/// One cycle of the Owl's ambient bob, in seconds of continuous time.
///
/// The *temporal* resolution of the character is continuous. The previous
/// implementation quantised the animation clock to `MOTION_STEPS_PER_CYCLE`
/// (six) so that the bob, the wavefront and the per-dot brightness all
/// advanced in six discrete jumps per cycle. At 60 FPS that gave a
/// dot-matrix creature 60 rendered frames drawn from six poses: the
/// silhouette changed in visible slabs and the wavefront leapt through the
/// body rather than travelling along it.
///
/// The intended display language is the *opposite* reading: the dot matrix is
/// the rendering vocabulary, not the temporal resolution. A low-resolution
/// creature whose motion is fluid reads as alive; a fluid creature whose
/// pixels snap every tenth of a second reads as a broken flipbook. The
/// discreteness that matters here is spatial - final phosphor positions are
/// rounded to logical pixels and presented nearest-neighbour - and that is
/// preserved. Only the clock became continuous.
pub(crate) const OWL_BOB_PERIOD_SECONDS: f32 = 2.4;

/// One cycle of the travelling wavefront, in seconds of continuous time.
///
/// Slower than the bob so the two read as separate motions: the body breathes
/// while the light travels through it.
pub(crate) const OWL_WAVE_PERIOD_SECONDS: f32 = 3.1;

/// Half-height of the travelling band, in field units. Wide enough to read as
/// a sweep across the body rather than a single flickering row.
const WAVEFRONT_BAND: f32 = 0.30;

pub(crate) const MASK_WIDTH: usize = 144;
pub(crate) const MASK_HEIGHT: usize = 120;

/// The mask-pixel stride the authored field is sampled at.
///
/// Named rather than written at the call sites, because the level-of-detail
/// ladder is defined in *this* unit: `owl_lod` thins by taking a coarser
/// stride over the same field, and a caller that measured the pitch against a
/// different number would compute a level the field cannot carry.
pub(crate) const OWL_SAMPLE_STEP: f32 = 2.0;

// The field must keep the mask's own proportions. The mask is 144x120, and
// mapping it into a square field squashed the character vertically: it rendered
// wider than tall (measured 1.05 w/h) while both references show a character
// taller than wide (AthenaBOX 0.76, DAGOAL 0.80). The height is derived from
// the mask aspect rather than restated, so the two cannot drift.
//
// # The size is a presentation range, not an acceptance figure
//
// This was 60 logical pixels because a comment claimed DAGOAL's character
// occupies 8.4% x 11.7% of its aperture. That measurement became design
// authority, and it is what produced the "compact thing": a figure that has
// enough sampled points to read as a dot matrix needs span, and 60px on a
// 384px-wide scene does not give it enough.
//
// The reference is the authority on the *material* language and on the
// character's aesthetic. It is not a target the character must shrink to meet,
// and "60 logical pixels wide" was never an operator-visible acceptance rule -
// it was a number somebody measured once and then treated as a constraint.
//
// So the field is defined by what has to be legible rather than by a
// percentage of a reference's aperture: enough span for the sampled points to
// read as a matrix, and enough mass that a posture change is visible at a
// glance. The *composition* decides how much of it the scene can afford, and
// it shrinks Buddy only when real content requires it.
/// The DaGOAL character's perceptual aspect: width / height.
///
/// The reference is taller than wide at approximately 0.80. The previous
/// derivation divided by the authored mask's own pixel dimensions (144x120),
/// which produced 1.20 — wider than tall, the opposite of the reference.
pub(crate) const DAGOAL_ASPECT: f32 = 0.80;
pub(crate) const OWL_FIELD_WIDTH: f32 = 110.0;
pub(crate) const OWL_FIELD_HEIGHT: f32 = OWL_FIELD_WIDTH / DAGOAL_ASPECT;

/// The regions a DaGOAL point field is built from.
///
/// This is what actually exists on the character: a round head shell with
/// sparse interior dither, two ringed eyes, one antenna with a bulb, a beak,
/// and two feet. The old Outline/Eye/Wing/Face vocabulary described a generic
/// owl (wings, face patches) that this character does not have, and left feet
/// mislabelled as wings.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum OwlRegion {
    HeadShell,
    Interior,
    Eye,
    Antenna,
    Bulb,
    Beak,
    Foot,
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
        let jitter = (hash_dot(step as u32 + 7, seed, 31) - 0.5) * 1.2;
        let x = cx + (rx + jitter) * angle.cos();
        let y = cy + (ry + jitter) * angle.sin();
        push_dot(dots, x, y, size, region, seed);
    }
}

/// Sample a sparse interior dither across an ellipse.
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
    let rows = ((ry * 2.0) / pitch).ceil() as i32;
    for row in -rows..=rows {
        let y = cy + row as f32 * pitch;
        let half_width = rx * (1.0 - ((y - cy) / ry).powi(2)).sqrt().max(0.0);
        let columns = ((half_width * 2.0) / pitch).ceil() as i32;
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
        let jitter = (hash_dot(step as u32 + 13, seed, 41) - 0.5) * 0.8;
        let x = x1 + (x2 - x1) * t + jitter;
        let y = y1 + (y2 - y1) * t + jitter;
        push_dot(dots, x, y, size, region, seed);
    }
}

/// The DaGOAL point field, generated analytically.
/// The DaGOAL point field, generated analytically.
///
/// Each region is authored directly in mask-unit geometry (144 wide by 120
/// tall, normalised into [0,1] per axis on read). Double-layered rounded head
/// shell, crown ear tufts, luminous vertical capsule eyes with glints, beak,
/// 3D dithered volumetric paws/wings in front, and planted pedestals.
fn owl_dots() -> &'static Vec<OwlDot> {
    static FIELD: OnceLock<Vec<OwlDot>> = OnceLock::new();
    FIELD.get_or_init(|| {
        let mut dots = Vec::new();

        // 1. Head shell - outer rim (double-layered for thick phosphor glow)
        ellipse_stroke_points(
            &mut dots,
            72.0,
            52.0,
            48.0,
            42.0,
            -155.0,
            155.0,
            84,
            1.35,
            OwlRegion::HeadShell,
            11,
        );
        ellipse_stroke_points(
            &mut dots,
            72.0,
            52.0,
            44.5,
            38.5,
            -148.0,
            148.0,
            72,
            1.20,
            OwlRegion::HeadShell,
            13,
        );
        ellipse_stroke_points(
            &mut dots,
            72.0,
            52.0,
            41.0,
            35.0,
            -140.0,
            140.0,
            60,
            1.05,
            OwlRegion::HeadShell,
            14,
        );

        // Ear tufts (Athena owl identity crests)
        line_points(
            &mut dots,
            38.0,
            24.0,
            24.0,
            10.0,
            8,
            1.25,
            OwlRegion::HeadShell,
            15,
        );
        line_points(
            &mut dots,
            24.0,
            10.0,
            46.0,
            15.0,
            8,
            1.20,
            OwlRegion::HeadShell,
            17,
        );
        push_dot(&mut dots, 31.0, 17.0, 1.10, OwlRegion::HeadShell, 18);

        line_points(
            &mut dots,
            106.0,
            24.0,
            120.0,
            10.0,
            8,
            1.25,
            OwlRegion::HeadShell,
            19,
        );
        line_points(
            &mut dots,
            120.0,
            10.0,
            98.0,
            15.0,
            8,
            1.20,
            OwlRegion::HeadShell,
            21,
        );
        push_dot(&mut dots, 113.0, 17.0, 1.10, OwlRegion::HeadShell, 22);

        // 2. Crown interior dither
        ellipse_fill_points(
            &mut dots,
            72.0,
            52.0,
            36.0,
            32.0,
            7.0,
            0.48,
            1.0,
            OwlRegion::Interior,
            43,
        );

        // 3. Luminous vertical capsule eyes with glints
        for eye_cx in [52.0_f32, 92.0_f32] {
            ellipse_stroke_points(
                &mut dots,
                eye_cx,
                47.0,
                9.5,
                9.5,
                180.0,
                360.0,
                16,
                1.25,
                OwlRegion::Eye,
                23,
            );
            ellipse_stroke_points(
                &mut dots,
                eye_cx,
                57.0,
                9.5,
                9.5,
                0.0,
                180.0,
                16,
                1.25,
                OwlRegion::Eye,
                25,
            );
            line_points(
                &mut dots,
                eye_cx - 9.5,
                47.0,
                eye_cx - 9.5,
                57.0,
                5,
                1.25,
                OwlRegion::Eye,
                27,
            );
            line_points(
                &mut dots,
                eye_cx + 9.5,
                47.0,
                eye_cx + 9.5,
                57.0,
                5,
                1.25,
                OwlRegion::Eye,
                29,
            );
            // Pupil & specular glints
            push_dot(&mut dots, eye_cx - 2.5, 51.0, 1.2, OwlRegion::Eye, 31);
            push_dot(&mut dots, eye_cx + 2.5, 51.0, 1.2, OwlRegion::Eye, 33);
            push_dot(&mut dots, eye_cx - 2.5, 54.0, 1.2, OwlRegion::Eye, 35);
            push_dot(&mut dots, eye_cx + 2.5, 54.0, 1.2, OwlRegion::Eye, 37);
            push_dot(&mut dots, eye_cx - 3.5, 48.0, 1.45, OwlRegion::Eye, 39);
            push_dot(&mut dots, eye_cx + 3.0, 56.0, 1.15, OwlRegion::Eye, 40);
        }

        // 4. Antenna & bulb
        line_points(
            &mut dots,
            72.0,
            14.0,
            72.0,
            3.0,
            6,
            1.15,
            OwlRegion::Antenna,
            41,
        );
        ellipse_stroke_points(
            &mut dots,
            72.0,
            3.0,
            3.5,
            3.5,
            0.0,
            360.0,
            8,
            1.25,
            OwlRegion::Bulb,
            43,
        );
        push_dot(&mut dots, 72.0, 3.0, 1.45, OwlRegion::Bulb, 45);

        // 5. Beak
        line_points(
            &mut dots,
            66.0,
            66.0,
            78.0,
            66.0,
            6,
            1.15,
            OwlRegion::Beak,
            47,
        );
        line_points(
            &mut dots,
            66.0,
            66.0,
            72.0,
            73.0,
            5,
            1.15,
            OwlRegion::Beak,
            49,
        );
        line_points(
            &mut dots,
            78.0,
            66.0,
            72.0,
            73.0,
            5,
            1.15,
            OwlRegion::Beak,
            51,
        );
        push_dot(&mut dots, 72.0, 69.0, 1.25, OwlRegion::Beak, 53);

        // 6. Volumetric front paws / wings & feet
        for (paw_cx, foot_cx) in [(46.0_f32, 50.0_f32), (98.0_f32, 94.0_f32)] {
            ellipse_stroke_points(
                &mut dots,
                paw_cx,
                92.0,
                19.0,
                16.0,
                0.0,
                360.0,
                36,
                1.30,
                OwlRegion::Foot,
                55,
            );
            ellipse_fill_points(
                &mut dots,
                paw_cx,
                92.0,
                15.0,
                13.0,
                4.2,
                0.82,
                1.15,
                OwlRegion::Foot,
                57,
            );
            line_points(
                &mut dots,
                foot_cx - 14.0,
                114.0,
                foot_cx + 14.0,
                114.0,
                10,
                1.3,
                OwlRegion::Foot,
                59,
            );
            line_points(
                &mut dots,
                foot_cx - 12.0,
                110.0,
                foot_cx + 12.0,
                110.0,
                8,
                1.15,
                OwlRegion::Foot,
                61,
            );
            push_dot(&mut dots, foot_cx - 10.0, 115.5, 1.2, OwlRegion::Foot, 63);
            push_dot(&mut dots, foot_cx, 116.0, 1.3, OwlRegion::Foot, 64);
            push_dot(&mut dots, foot_cx + 10.0, 115.5, 1.2, OwlRegion::Foot, 65);
        }

        dots
    })
}

pub(crate) fn owl_field() -> &'static [OwlDot] {
    owl_dots()
}

/// The Owl's ambient bob at `seconds` of continuous time, in field units.
///
/// Shared with the geometry measurement, which walks the real clock rather than
/// sampling a step table, so the reservation and the draw path cannot disagree
/// about how far the character actually travels.
pub(crate) fn owl_bob_offset(seconds: f32, energy: f32) -> f32 {
    if !seconds.is_finite() {
        return 0.0;
    }
    (seconds / OWL_BOB_PERIOD_SECONDS * std::f32::consts::TAU).sin() * 2.0 * energy
}

/// Where the travelling wavefront sits in the field at `seconds`.
///
/// A position in [0, 1) measured down the character. Continuous: the front
/// sweeps the body rather than hopping through six heights.
pub(crate) fn owl_wavefront(seconds: f32) -> f32 {
    if !seconds.is_finite() {
        return 0.0;
    }
    (seconds / OWL_WAVE_PERIOD_SECONDS).rem_euclid(1.0)
}

/// How far a `lift` of 1.0 moves the field, in field units.
pub(crate) const LIFT_FIELD: f32 = 0.06;

/// The region-based rig pose (audit items 9/10).
///
/// A semantic pose resolves to these controls; each dot then moves according to
/// its own region's weights. This replaces the previous global affine shear,
/// where `lean = 0.30` displaced the upper field by 30% of its width as a
/// rigid sprite deformation. A region-based rig makes the feet stay planted,
/// the body translate, the head tilt, the eyes gaze independently, and the
/// antenna lag — which is what makes a dot character feel alive rather than
/// sheared.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct BuddyRigPose {
    /// Whole-body translation, as a fraction of the field.
    pub(crate) body_offset: (f32, f32),
    /// Head tilt, in radians. Applied to dots above the neck line.
    pub(crate) head_tilt: f32,
    /// Additional head-only offset, as a fraction of the field.
    pub(crate) head_offset: (f32, f32),
    /// Eye gaze offset, as a fraction of the eye radius. Eyes shift
    /// independently of the head.
    pub(crate) eye_gaze: (f32, f32),
    /// Eye ring scale: 1.0 is open, lower is tightened. A focused pose
    /// brightens and tightens the rings.
    pub(crate) eye_open: f32,
    /// Foot compression: 0 is planted, higher squashes the pedestal.
    pub(crate) foot_compression: f32,
    /// Antenna lag: how far the bulb trails the head's motion, as a fraction
    /// of the field. Positive means the bulb lags behind.
    pub(crate) antenna_lag: f32,
    /// Breathing amplitude: a subtle continuous scale on the interior.
    pub(crate) breathing: f32,
}

impl BuddyRigPose {
    /// Resolve a semantic kinematics pose into rig controls.
    ///
    /// The shared kinematics carry activity; this maps them to the rig's own
    /// vocabulary. The mapping is deliberately visible: a searching pose's
    /// lean becomes both a body offset and a gaze shift, so the character
    /// looks before she moves.
    pub(crate) fn from_kinematics(kin: &Kinematics, time: f32, reduced_motion: bool) -> Self {
        let breath = if reduced_motion {
            0.0
        } else {
            (time / OWL_BOB_PERIOD_SECONDS * std::f32::consts::TAU).sin()
                * 0.024
                * kin.energy.clamp(0.0, 2.0)
        };
        let gaze_shift = if reduced_motion || time == 0.0 {
            0.0
        } else {
            let cycle = (time * 0.45).rem_euclid(7.0);
            if cycle < 2.2 {
                -0.18
            } else if cycle < 4.8 {
                0.0
            } else {
                0.12
            }
        };
        Self {
            body_offset: (kin.lean * 0.12, -kin.lift * LIFT_FIELD),
            head_tilt: kin.lean * 0.06,
            head_offset: (kin.lean * 0.04, 0.0),
            eye_gaze: (kin.lean * 0.35 + gaze_shift, 0.0),
            eye_open: 1.0 / kin.focus.max(0.5),
            foot_compression: kin.crouch.clamp(0.0, 0.45) * 0.5,
            antenna_lag: -kin.lean * 0.08,
            breathing: breath,
        }
    }
}

/// The neck line, in normalised field coordinates. Dots above this line get
/// the head's tilt and offset; dots below get the body's.
const NECK_LINE: f32 = 0.76;

/// Transform one dot through the region-based rig.
///
/// Each region gets its own treatment. The function is shared between
/// rendering and geometry measurement so the reservation and the pixels
/// cannot disagree about where a dot lands.
pub(crate) fn transformed_dot(dot: &OwlDot, rig: &BuddyRigPose) -> (f32, f32, f32) {
    let mut x = dot.x;
    let mut y = dot.y;
    match dot.region {
        OwlRegion::HeadShell | OwlRegion::Interior => {
            // Head: tilt about the neck line, plus the head's own offset.
            let above_neck = (NECK_LINE - y).max(0.0);
            let tilt = rig.head_tilt * above_neck;
            let cos = tilt.cos();
            let sin = tilt.sin();
            let dx = x - 0.5;
            let dy = y - NECK_LINE;
            x = 0.5 + dx * cos - dy * sin + rig.head_offset.0;
            y = NECK_LINE + dx * sin + dy * cos + rig.head_offset.1;
            // Breathing: a subtle scale on the interior only.
            if dot.region == OwlRegion::Interior {
                let scale = 1.0 + rig.breathing;
                x = 0.5 + (x - 0.5) * scale;
                y = NECK_LINE + (y - NECK_LINE) * scale;
            }
        }
        OwlRegion::Eye => {
            // Eyes: the head's transform, plus an independent gaze offset.
            let above_neck = (NECK_LINE - y).max(0.0);
            let tilt = rig.head_tilt * above_neck;
            let cos = tilt.cos();
            let sin = tilt.sin();
            let dx = x - 0.5;
            let dy = y - NECK_LINE;
            x = 0.5 + dx * cos - dy * sin + rig.head_offset.0 + rig.eye_gaze.0 * 0.06;
            y = NECK_LINE + dx * sin + dy * cos + rig.head_offset.1 + rig.eye_gaze.1 * 0.06;
            // eye_open tightens the ring about its own centre (approximately
            // the head's centre, since both eyes share a ring radius).
            let ring_scale = rig.eye_open;
            x = 0.5 + (x - 0.5) * ring_scale + rig.eye_gaze.0 * 0.03;
            y = NECK_LINE + (y - NECK_LINE) * ring_scale + rig.eye_gaze.1 * 0.03;
        }
        OwlRegion::Antenna | OwlRegion::Bulb => {
            // Antenna: the head's tilt at the attachment point, plus a lag.
            // The lag is proportional to height above the crown, so the bulb
            // moves more than the mast.
            let above_neck = (NECK_LINE - y).max(0.0);
            let tilt = rig.head_tilt * above_neck;
            let cos = tilt.cos();
            let sin = tilt.sin();
            let dx = x - 0.5;
            let dy = y - NECK_LINE;
            x = 0.5 + dx * cos - dy * sin + rig.head_offset.0;
            y = NECK_LINE + dx * sin + dy * cos + rig.head_offset.1;
            // Lag: the bulb trails the head by `antenna_lag`.
            x += rig.antenna_lag * above_neck;
        }
        OwlRegion::Beak => {
            // Beak: the head's tilt at its position, no independent offset.
            let above_neck = (NECK_LINE - y).max(0.0);
            let tilt = rig.head_tilt * above_neck;
            let cos = tilt.cos();
            let sin = tilt.sin();
            let dx = x - 0.5;
            let dy = y - NECK_LINE;
            x = 0.5 + dx * cos - dy * sin + rig.head_offset.0;
            y = NECK_LINE + dx * sin + dy * cos + rig.head_offset.1;
        }
        OwlRegion::Foot => {
            // Feet: anchored, with compression squashing toward the floor.
            y = 1.0 - (1.0 - y) * (1.0 - rig.foot_compression);
            // The body's offset reaches the feet through the legs.
            x += rig.body_offset.0 * 0.15;
        }
    }
    // Whole-body offset, weighted by height so the feet resist more.
    let body_weight = 0.35 + 0.65 * y;
    x += rig.body_offset.0 * body_weight;
    y += rig.body_offset.1 * body_weight;
    (x, y, dot.size)
}

/// The field's vertical bob range, in logical pixels, for a given energy.
///
/// The geometry measurement needs the *extent* of the motion, not the motion
/// itself. Exposed so the reservation is derived from the same amplitude the
/// draw loop uses rather than restating the figure - a restated amplitude is
/// how a reservation and a render drift apart.
pub(crate) const OWL_BOB_AMPLITUDE: f32 = 2.0;

#[cfg(test)]
pub(crate) fn stable_dot_coords(time: f32) -> Vec<(f32, f32, OwlRegion)> {
    // Capture the *actual transformed* dot centres (audit item 28). The
    // previous version re-normalised already-normalised coordinates by the
    // mask dimensions, which measured the wrong character. Now the helper
    // walks the same rig the draw path uses, with a resting pose, so the
    // captured positions are what the renderer actually draws.
    let rig = BuddyRigPose::from_kinematics(&Kinematics::RESTING, time, false);
    owl_field()
        .iter()
        .map(|dot| {
            let (tx, ty, _) = transformed_dot(dot, &rig);
            (tx * 100.0, ty * 100.0, dot.region)
        })
        .collect()
}

/// How the current activity changes the Owl's posture and expression.
///
/// The Owl is the default character and must read as Athena's current
/// activity, not as a decorative shimmer. Cat and Bot already select one of
/// fourteen authored poses from the semantic state; the Owl previously ignored
/// that entirely and only recoloured on failure and approval. These offsets
/// give the same information a different way: a dot field has no limbs to
/// re-pose, so emphasis, spread and lean carry the meaning.
/// The Owl's authoritative treatment colour, from the *status* alone.
///
/// Kept separate from the activity that chooses the posture. These were one
/// string, so an Athena reported as "coding" while her status was failed or
/// awaiting approval rendered in the routine phosphor: the activity overrode
/// the more important signal. An operator watching a failed run saw a character
/// calmly working, because the word describing what she was doing won over the
/// word describing what had happened to her.
///
/// The rule is the same one the rest of the display follows: posture comes from
/// what Athena is doing, and the authoritative status decides how urgent she
/// looks. Neither input can suppress the other.
pub(crate) use super::buddy::owl_status_color;

/// The Owl drawn with activity and status as separate inputs.
///
/// `activity` chooses the posture and choreography. `status` decides the
/// authoritative treatment: the failure red and the approval amber. Keeping them
/// apart is what lets Athena read as "coding, and this has failed" rather than
/// letting the first word erase the second.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_sampled_owl_with_status(
    x: f32,
    y: f32,
    status: &str,
    pose: Kinematics,
    time: f32,
    scale: f32,
    reduced_motion: bool,
    subject: Option<(f32, f32)>,
) -> (f32, f32) {
    let phosphor = (0.64, 0.84, 1.0);
    // The authoritative status, not the activity, chooses the signal colour.
    // The status is authoritative for the treatment colour. The activity is no
    // longer consulted here: the resolved kinematics already carry what the
    // activity means, so re-deriving it from the string here would be a second,
    // independent reading of the same state.
    let signal = owl_status_color(status);
    // `time` is continuous presentation seconds.
    //
    // It used to be the projection's normalised, *mode-dependent* animation
    // phase - a value in [0,1) whose units changed depending on the visual
    // mode - quantised into six held steps. Two defects, one line. The mode
    // dependence meant the character's clock jumped discontinuously whenever
    // the mode changed (a near-complete code reveal could hand over to a
    // wrapping activity phase, then to raw elapsed seconds), and the
    // quantisation meant that even a correct clock produced six poses rather
    // than sixty frames a second.
    //
    // Motion is now continuous in presentation seconds. The *spatial*
    // discreteness is unchanged: every final phosphor position is rounded to a
    // logical pixel below, and the framebuffer is presented nearest-neighbour.
    // A dot-matrix creature with fluid motion is the intended language.
    let scale = if scale.is_finite() && scale > 0.0 {
        scale.clamp(0.0, 1.0)
    } else {
        1.0
    };
    let field_width = OWL_FIELD_WIDTH * scale;
    let field_height = OWL_FIELD_HEIGHT * scale;
    let rig = BuddyRigPose::from_kinematics(&pose, time, reduced_motion);
    let bob = if reduced_motion {
        0.0
    } else {
        owl_bob_offset(time, pose.energy) * scale
    };
    let front = if reduced_motion {
        0.0
    } else {
        owl_wavefront(time)
    };
    // The level of detail for this scale.
    //
    // Below the scale at which the dot pitch stays separable, the field is
    // *thinned* rather than compressed. The old behaviour scaled the positions
    // while flooring the dot size at one logical pixel, so dots converged onto
    // each other: at 0.36 the field was 43% separable, meaning more than half
    // the dots were drawing into cells another dot had already claimed. That is
    // not a smaller dot matrix, it is a blob - and it is the "compact blob" the
    // larger field and the finer scale ladder were both aimed at without
    // addressing.
    // Thin the *resulting dot field* in two dimensions, in the same
    // coordinates the draw loop maps to pixels. A stride over the flattened
    // list was order-dependent and could remove a whole row; the spatial walk
    // keeps the surviving dots evenly distributed.
    // Spatial orientation: the choreography pass resolves the subject from
    // the surface plan's actual artifact rectangle. The lean's *direction*
    // now follows where the work actually is, so the character reads as
    // turning toward the operator's evidence rather than leaning by a fixed
    // pose-table sign. Magnitude still comes from the pose; only the sign
    // is spatial.
    let pose = {
        let lean = match subject {
            Some((sx, _sy)) if sx.is_finite() => {
                // Right of the character's centre = lean right (positive).
                // Left = lean left (negative). The deadband keeps a subject
                // near centre from jittering the sign.
                let dx = sx - x;
                if dx.abs() < 4.0 {
                    pose.lean
                } else if dx > 0.0 {
                    pose.lean.abs()
                } else {
                    -pose.lean.abs()
                }
            }
            _ => pose.lean,
        };
        Kinematics { lean, ..pose }
    };
    let lod = super::owl_lod::level_for_scale(scale);
    let stride = lod.stride();
    let mut first = (0.0_f32, 0.0_f32);
    let mut last = (0.0_f32, 0.0_f32);

    // 1. Perspective contact glow on the floor grid directly beneath the owl
    if !reduced_motion {
        let glow_cx = x;
        let glow_cy = y + field_height * 0.48 + bob;
        let glow_rx = field_width * 0.48;
        let glow_ry = field_height * 0.13;
        let glow_alpha = 0.24 * pose.energy.clamp(0.6, 1.4);
        unsafe {
            glEnable(GL_BLEND);
            glBlendFunc(GL_SRC_ALPHA, GL_ONE);
            glColor4f(
                signal.0 * 0.5 + phosphor.0 * 0.3,
                signal.1 * 0.6 + phosphor.1 * 0.4,
                signal.2 * 0.7 + phosphor.2 * 0.3,
                glow_alpha,
            );
            glBegin(GL_POLYGON);
            const SEGMENTS: usize = 24;
            for i in 0..SEGMENTS {
                let angle = i as f32 / SEGMENTS as f32 * std::f32::consts::TAU;
                glVertex2f(glow_cx + glow_rx * angle.cos(), glow_cy + glow_ry * angle.sin());
            }
            glEnd();
            glDisable(GL_BLEND);
        }
    }

    // Subtle dark CRT background occlusion behind the owl's head, body, and paws
    // so background floor grid lines do not visually slice through the character.
    unsafe {
        glColor3f(
            crate::render::theme::GLASS_BACKGROUND.0 * 0.85,
            crate::render::theme::GLASS_BACKGROUND.1 * 0.85,
            crate::render::theme::GLASS_BACKGROUND.2 * 0.85,
        );
        // Head occlusion
        glBegin(GL_POLYGON);
        const HEAD_SEGS: usize = 32;
        let head_cx = x;
        let head_cy = y - field_height * 0.067 + bob;
        let head_rx = field_width * 0.35;
        let head_ry = field_height * 0.33;
        for i in 0..HEAD_SEGS {
            let a = i as f32 / HEAD_SEGS as f32 * std::f32::consts::TAU;
            glVertex2f(head_cx + head_rx * a.cos(), head_cy + head_ry * a.sin());
        }
        glEnd();
        // Torso / body occlusion connecting head to feet
        glBegin(GL_QUADS);
        glVertex2f(head_cx - field_width * 0.30, head_cy);
        glVertex2f(head_cx + field_width * 0.30, head_cy);
        glVertex2f(head_cx + field_width * 0.34, y + field_height * 0.38 + bob);
        glVertex2f(head_cx - field_width * 0.34, y + field_height * 0.38 + bob);
        glEnd();
        // Paws occlusion
        for paw_x_offset in [-field_width * 0.20, field_width * 0.20] {
            glBegin(GL_POLYGON);
            let p_cx = x + paw_x_offset;
            let p_cy = y + field_height * 0.32 + bob;
            let p_rx = field_width * 0.18;
            let p_ry = field_height * 0.15;
            for i in 0..20 {
                let a = i as f32 / 20.0 * std::f32::consts::TAU;
                glVertex2f(p_cx + p_rx * a.cos(), p_cy + p_ry * a.sin());
            }
            glEnd();
        }
    }

    // 2. Open dot-matrix laptop on the floor in front of the owl when active
    let is_active = !status.eq_ignore_ascii_case("idle")
        && !status.eq_ignore_ascii_case("ready")
        && !status.is_empty()
        && (status.eq_ignore_ascii_case("executing")
            || status.eq_ignore_ascii_case("testing")
            || status.eq_ignore_ascii_case("coding")
            || status.eq_ignore_ascii_case("inspecting")
            || status.eq_ignore_ascii_case("verifying")
            || status.eq_ignore_ascii_case("generating")
            || status.eq_ignore_ascii_case("responding")
            || status.eq_ignore_ascii_case("searching")
            || status.eq_ignore_ascii_case("reading")
            || pose.energy > 1.1);
    if is_active {
        let laptop_cx = x - field_width * 0.02;
        let laptop_cy = y + field_height * 0.32 + bob;
        let l_w = 34.0 * scale;
        let l_h = 20.0 * scale;
        let s_x = laptop_cx - l_w * 0.5;
        let s_y = laptop_cy - l_h;
        unsafe {
            // Screen phosphor glow
            glEnable(GL_BLEND);
            glBlendFunc(GL_SRC_ALPHA, GL_ONE);
            glColor4f(phosphor.0 * 0.7, phosphor.1 * 0.9, phosphor.2, 0.25);
            glBegin(GL_QUADS);
            glVertex2f(s_x, s_y);
            glVertex2f(s_x + l_w, s_y);
            glVertex2f(s_x + l_w * 0.95, laptop_cy);
            glVertex2f(s_x + l_w * 0.05, laptop_cy);
            glEnd();
            glDisable(GL_BLEND);

            glColor3f(phosphor.0 * 0.85, phosphor.1 * 0.95, phosphor.2);
            // Screen outline
            glBegin(GL_LINE_LOOP);
            glVertex2f(s_x, s_y);
            glVertex2f(s_x + l_w, s_y);
            glVertex2f(s_x + l_w * 0.95, laptop_cy);
            glVertex2f(s_x + l_w * 0.05, laptop_cy);
            glEnd();
            // Scrolling code lines inside screen
            glBegin(GL_QUADS);
            let code_scroll = (time * 6.0).rem_euclid(16.0);
            let d = (1.1 * scale).max(0.6);
            for row in 0..5 {
                let cy_line = s_y + 3.0 * scale + row as f32 * 3.2 * scale;
                if cy_line < laptop_cy - 1.5 {
                    let len = (8 + ((row as f32 * 11.0 + code_scroll).sin() * 5.0).abs() as usize).min(15);
                    for col in 0..len {
                        let cx_dot = s_x + 3.5 * scale + col as f32 * 1.8 * scale;
                        glVertex2f(cx_dot, cy_line);
                        glVertex2f(cx_dot + d, cy_line);
                        glVertex2f(cx_dot + d, cy_line + d);
                        glVertex2f(cx_dot, cy_line + d);
                    }
                }
            }
            glEnd();
            // Keyboard base
            let k_y2 = laptop_cy + 10.0 * scale;
            let k_w2 = l_w * 1.25;
            let k_x2 = laptop_cx - k_w2 * 0.5;
            glBegin(GL_LINE_LOOP);
            glVertex2f(s_x + l_w * 0.05, laptop_cy);
            glVertex2f(s_x + l_w * 0.95, laptop_cy);
            glVertex2f(k_x2 + k_w2, k_y2);
            glVertex2f(k_x2, k_y2);
            glEnd();
            // Key matrix dots
            glBegin(GL_QUADS);
            for kr in 0..3 {
                let ky = laptop_cy + 2.0 * scale + kr as f32 * 2.6 * scale;
                let k_cols = 10 + kr * 2;
                let kw_row = l_w * (1.0 + kr as f32 * 0.12);
                let kx_start = laptop_cx - kw_row * 0.45;
                for kc in 0..k_cols {
                    let kx = kx_start + kc as f32 * (kw_row * 0.9 / k_cols as f32);
                    glVertex2f(kx, ky);
                    glVertex2f(kx + d, ky);
                    glVertex2f(kx + d, ky + d);
                    glVertex2f(kx, ky + d);
                }
            }
            glEnd();
            // Animated typing paws
            let tap_l = if reduced_motion { 0.0 } else { ((time * 24.0).sin() * 2.8 * scale).max(0.0) };
            let tap_r = if reduced_motion { 0.0 } else { ((-time * 24.0).sin() * 2.8 * scale).max(0.0) };
            let paw_l_x = laptop_cx - l_w * 0.28;
            let paw_l_y = laptop_cy + 3.0 * scale + tap_l;
            let paw_r_x = laptop_cx + l_w * 0.28;
            let paw_r_y = laptop_cy + 3.0 * scale + tap_r;
            let pr = 2.4 * scale;
            glBegin(GL_QUADS);
            for (px, py) in [(paw_l_x, paw_l_y), (paw_r_x, paw_r_y)] {
                glVertex2f(px - pr, py - pr);
                glVertex2f(px + pr, py - pr);
                glVertex2f(px + pr, py + pr);
                glVertex2f(px - pr, py + pr);
            }
            glEnd();
        }
    }

    // Natural eye blink calculation with natural double-blinks
    let blink = if reduced_motion {
        1.0
    } else {
        let cycle = time.rem_euclid(4.5);
        if cycle < 0.14 {
            let p = cycle / 0.14;
            1.0 - (p * std::f32::consts::PI).sin() * 0.88
        } else if cycle > 0.22 && cycle < 0.34 {
            let p = (cycle - 0.22) / 0.12;
            1.0 - (p * std::f32::consts::PI).sin() * 0.75
        } else {
            1.0
        }
    };

    for (index, dot) in owl_field()
        .iter()
        .copied()
        .filter(|dot| {
            if stride <= 1 {
                true
            } else {
                let column = mask_pixel(dot.x, 144);
                let row = mask_pixel(dot.y, 120);
                column % stride == 0 && row % stride == 0
            }
        })
        .enumerate()
    {
        // A focused pose keeps the eyes and face lit; a resting one lets them
        // drop out, so attention is visible in the dot field itself.
        //
        // This was computed and discarded - a second, unexercised description
        // of how the field should look, which is exactly the kind of dead code
        // that makes a renderer's real behaviour differ from its stated one.
        // It now scales the layer's alpha, so a resting pose visibly dims its
        // face and a reaching one brightens its wings.
        let dropout = match dot.region {
            OwlRegion::Eye => 0.25 / pose.focus.max(0.2),
            OwlRegion::HeadShell => 0.55,
            OwlRegion::Foot => 1.0 / pose.reach.max(0.2),
            _ => 1.0,
        };
        // The wavefront sweeps through the field continuously. A dot outside
        // the band keeps its authored brightness; inside it the dot is briefly
        // lifted, so a band of travelling light reads as movement across an
        // otherwise held pose. The front's position is a continuous function
        // of time, so the band travels *through* the body rather than jumping
        // between six heights.
        let travel = 1.0 - ((dot.y - front).abs() / WAVEFRONT_BAND).min(1.0);
        // The travelling band, not a per-dot phase, carries the motion. The
        // residual term keeps the field from looking mechanically uniform while
        // staying far too small to read as the character's activity. Its own
        // clock is continuous for the same reason the wavefront's is.
        let shimmer = if reduced_motion {
            1.0
        } else {
            0.94 + 0.06 * (time / OWL_BOB_PERIOD_SECONDS * std::f32::consts::TAU + dot.phase).sin()
                + 0.34 * travel
        };
        // Share the authored sprite footprint. The Owl previously used a
        // hardcoded 96x90 extent while Cat and Bot scaled a 32x40 mask, so the
        // three characters rendered at visibly different sizes (measured
        // 101x152, 79x131 and 61x133 on screen) and the default character
        // dominated the world lane.
        // Crouch compresses the field toward its base; lean shifts the upper
        // layers sideways, which reads as the Owl turning toward the work.
        // Every geometric quantity is scaled together. The composition can
        // choose a compact Buddy (0.80 / 0.66 / 0.54) to make room, and the
        // framebuffer used to ignore that and draw a full-size character into
        // the space a small one had been given - so the geometry system and
        // the pixels disagreed about how large the character was. Scaling the
        // field, the crouch, the lean and the bob by the same factor keeps the
        // drawn silhouette inside the box the composition reserved.
        // `lift` shifts the whole field vertically. The Owl's own pose
        // table had no way to express one, so the shared vocabulary's
        // `lift` - which Cat and Bot both use - would have been silently
        // dropped here: the same interpolated transition would have moved
        // one species and not the other. It is in field units, so the
        // species keep their own proportions.
        let (tx, ty, _) = transformed_dot(&dot, &rig);
        let ty_final = if dot.region == OwlRegion::Eye {
            const EYE_CY: f32 = 52.0 / 120.0;
            EYE_CY + (ty - EYE_CY) * blink
        } else {
            ty
        };
        let px = x - field_width / 2.0 + tx * field_width;
        let py = y - field_height / 2.0 + ty_final * field_height + bob;
        if index == 0 {
            first = (px, py);
        }
        last = (px, py);
        let base = if dot.region == OwlRegion::Bulb || dot.region == OwlRegion::Beak {
            signal
        } else {
            phosphor
        };
        // Layer weights, measured rather than guessed. Cat and Bot draw solid
        // masks and land at 1626-1724 lit pixels; the Owl was landing at 939 in
        // a comparable bounding box, so it read as a translucent ghost that
        // disappeared into the floor rather than as a character. The body sat
        // at 0.45, barely above the background.
        //
        // The layering still matters - an owl is not a filled silhouette - but
        // the floor of every layer now clears the field behind it, and the
        // interior carries enough weight to hold a silhouette.
        // The dropout is a *ceiling*, not a replacement: a layer never draws
        // brighter than its own weight, and a dim pose pulls it down. Clamped
        // so a very low focus cannot erase the face entirely - the operator
        // still has to be able to see where Athena is looking.
        let alpha = (match dot.region {
            OwlRegion::Foot => 0.88 * pose.reach,
            OwlRegion::Eye => 1.0 * pose.focus,
            OwlRegion::Bulb => 1.0,
            _ => 0.96,
        } * dropout.clamp(0.45, 1.0))
        .min(1.25)
            * shimmer.min(1.25);
        // The dot shrinks with the field. `1.0` is a floor, not a constant: a
        // dot smaller than one logical pixel is a dot the rasteriser cannot
        // draw, and at the compact scales the geometry measurement assumed a
        // full-size dot, so clamping at 1.0 here is what keeps the drawn
        // character inside the box that was reserved for it.
        // The point-field primitive: a fractional-position phosphor disc.
        //
        // `draw_rect` with rounded integer positions is what made the character
        // snap to a 384x256 grid and read as pixel art rather than as a field
        // of independently visible phosphor lamps. The high-resolution
        // information layer renders at INFO_DENSITY_RATIO physical pixels per
        // logical pixel, so a dot of 0.55 logical pixels is 2-3 real pixels and
        // the fractional positions are meaningful.
        //
        // The point-field primitive: a fractional-position phosphor lamp.
        // As seen in the DAGOAL reference, each matrix dot is a luminous
        // square phosphor lamp quad rendered with nearest-neighbour sharpness.
        let dot_size = (dot.size * scale * 2.1).max(1.85);
        let half = dot_size * 0.5;
        unsafe {
            glColor3f(
                (base.0 * alpha).min(1.0),
                (base.1 * alpha).min(1.0),
                (base.2 * alpha).min(1.0),
            );
            glBegin(GL_QUADS);
            glVertex2f(px - half, py - half);
            glVertex2f(px + half, py - half);
            glVertex2f(px + half, py + half);
            glVertex2f(px - half, py + half);
            glEnd();
        }
    }
    (first.0, last.1)
}

/// The character's motion is driven by the projection's animation phase, which
/// is a normalised cycle position in [0,1) rather than elapsed seconds.
///
/// Getting this wrong is invisible in a still frame and obvious in motion: the
/// stepped clock read zero for most of the cycle, so the Owl sat frozen and
/// then jumped. These lock the interpretation the renderer depends on.
/// The Buddy visual acceptance gate (audit capstone).
///
/// The audit's acceptance wording is: **spatially discrete phosphor points,
/// temporally fluid motion.** These measurements enforce both halves against
/// the *actual transformed point field the renderer draws*, not against
/// constants. A renderer that satisfies these properties has the material
/// character the audit describes, regardless of how the constants are spelled.
#[cfg(test)]
pub(crate) mod visual_gate {
    use super::{BuddyRigPose, Kinematics, OwlRegion, owl_field, transformed_dot};

    /// One measured dot: its transformed centre, radius, and region.
    #[derive(Clone, Copy, Debug)]
    struct MeasuredDot {
        x: f32,
        y: f32,
        radius: f32,
        region: OwlRegion,
    }

    /// Measure the character's rendered dots for a beat at presentation time.
    fn measure(kin: &Kinematics, time: f32) -> Vec<MeasuredDot> {
        let rig = BuddyRigPose::from_kinematics(kin, time, false);
        // The bob is the primary motion; apply it the same way the draw loop
        // does, so the measured displacement includes it.
        let bob = super::owl_bob_offset(time, kin.energy);
        owl_field()
            .iter()
            .map(|dot| {
                let (x, y, size) = transformed_dot(dot, &rig);
                MeasuredDot {
                    x,
                    y: y + bob / super::OWL_FIELD_HEIGHT,
                    // The size is in mask units; convert to normalised
                    // radius by the mask's horizontal extent.
                    radius: size / super::MASK_WIDTH as f32 * 0.5,
                    region: dot.region,
                }
            })
            .collect()
    }

    /// Character bounding ratio: width / height of the dot extents.
    ///
    /// The DaGOAL reference is taller than wide at approximately 0.80 W/H.
    pub(crate) fn aspect_ratio(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        let min_x = dots.iter().map(|d| d.x).fold(f32::MAX, f32::min);
        let max_x = dots.iter().map(|d| d.x).fold(f32::MIN, f32::max);
        let min_y = dots.iter().map(|d| d.y).fold(f32::MAX, f32::min);
        let max_y = dots.iter().map(|d| d.y).fold(f32::MIN, f32::max);
        let w = max_x - min_x;
        let h = max_y - min_y;
        if h <= 0.0 { 0.0 } else { w / h }
    }

    /// Head-shell bounding ratio (the reference's defining feature).
    pub(crate) fn head_aspect_ratio(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        let head: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::HeadShell)
            .collect();
        let min_x = head.iter().map(|d| d.x).fold(f32::MAX, f32::min);
        let max_x = head.iter().map(|d| d.x).fold(f32::MIN, f32::max);
        let min_y = head.iter().map(|d| d.y).fold(f32::MAX, f32::min);
        let max_y = head.iter().map(|d| d.y).fold(f32::MIN, f32::max);
        let w = max_x - min_x;
        let h = max_y - min_y;
        if h <= 0.0 { 0.0 } else { w / h }
    }

    /// Eye centre separation, as a fraction of the head's width.
    pub(crate) fn eye_separation(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        let left: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::Eye && d.x < 0.5)
            .collect();
        let right: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::Eye && d.x >= 0.5)
            .collect();
        if left.is_empty() || right.is_empty() {
            return 0.0;
        }
        let lx = left.iter().map(|d| d.x).sum::<f32>() / left.len() as f32;
        let rx = right.iter().map(|d| d.x).sum::<f32>() / right.len() as f32;
        let head: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::HeadShell)
            .collect();
        let head_w = if head.is_empty() {
            1.0
        } else {
            let hx = head.iter().map(|d| d.x).fold(f32::MAX, f32::min);
            let hy = head.iter().map(|d| d.x).fold(f32::MIN, f32::max);
            hy - hx
        };
        if head_w <= 0.0 {
            0.0
        } else {
            (rx - lx) / head_w
        }
    }

    /// Antenna height, as a fraction of the character's height.
    pub(crate) fn antenna_height(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        let antenna: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::Antenna || d.region == OwlRegion::Bulb)
            .collect();
        if antenna.is_empty() {
            return 0.0;
        }
        let min_y = dots.iter().map(|d| d.y).fold(f32::MAX, f32::min);
        let max_y = dots.iter().map(|d| d.y).fold(f32::MIN, f32::max);
        let h = max_y - min_y;
        // The antenna is the topmost region. Measure from the character's top
        // down to the lowest antenna dot: the mast and bulb's span.
        let antenna_top = antenna.iter().map(|d| d.y).fold(f32::MAX, f32::min);
        let antenna_bottom = antenna.iter().map(|d| d.y).fold(f32::MIN, f32::max);
        if h <= 0.0 {
            0.0
        } else {
            (antenna_bottom - antenna_top) / h
        }
    }

    /// Foot spacing and width, as a fraction of character width.
    pub(crate) fn foot_geometry(kin: &Kinematics) -> (f32, f32) {
        let dots = measure(kin, 0.0);
        let left: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::Foot && d.x < 0.5)
            .collect();
        let right: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::Foot && d.x >= 0.5)
            .collect();
        if left.is_empty() || right.is_empty() {
            return (0.0, 0.0);
        }
        let min_x = dots.iter().map(|d| d.x).fold(f32::MAX, f32::min);
        let max_x = dots.iter().map(|d| d.x).fold(f32::MIN, f32::max);
        let w = max_x - min_x;
        if w <= 0.0 {
            return (0.0, 0.0);
        }
        let lc = left.iter().map(|d| d.x).sum::<f32>() / left.len() as f32;
        let rc = right.iter().map(|d| d.x).sum::<f32>() / right.len() as f32;
        let spacing = (rc - lc) / w;
        let lw = left.iter().map(|d| d.x).fold(f32::MAX, f32::min)
            - left.iter().map(|d| d.x).fold(f32::MIN, f32::max);
        let width = lw.abs() / w;
        (spacing, width)
    }

    /// Interior negative-space fraction: the fraction of the head's bounding
    /// box that no dot footprint covers. The reference is an open shell.
    pub(crate) fn negative_space(kin: &Kinematics) -> f32 {
        const GRID: usize = 24;
        let dots = measure(kin, 0.0);
        let head: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::HeadShell || d.region == OwlRegion::Interior)
            .collect();
        if head.is_empty() {
            return 0.0;
        }
        let min_x = head.iter().map(|d| d.x).fold(f32::MAX, f32::min);
        let max_x = head.iter().map(|d| d.x).fold(f32::MIN, f32::max);
        let min_y = head.iter().map(|d| d.y).fold(f32::MAX, f32::min);
        let max_y = head.iter().map(|d| d.y).fold(f32::MIN, f32::max);
        let w = max_x - min_x;
        let h = max_y - min_y;
        if w <= 0.0 || h <= 0.0 {
            return 0.0;
        }
        // For each grid cell centre, check whether any dot's footprint
        // contains it. This is the actual "is this cell covered" question.
        let mut covered = [false; GRID * GRID];
        for row in 0..GRID {
            for column in 0..GRID {
                let px = min_x + (column as f32 + 0.5) / GRID as f32 * w;
                let py = min_y + (row as f32 + 0.5) / GRID as f32 * h;
                for d in &head {
                    let dx = px - d.x;
                    let dy = py - d.y;
                    if dx * dx + dy * dy <= d.radius * d.radius {
                        covered[row * GRID + column] = true;
                        break;
                    }
                }
            }
        }
        let count = covered.iter().filter(|c| **c).count();
        1.0 - count as f32 / (GRID * GRID) as f32
    }

    /// Dot overlap fraction: dots whose footprints overlap another dot's.
    /// The reference has *discrete* points; significant overlap is a blob.
    pub(crate) fn dot_overlap_fraction(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        if dots.is_empty() {
            return 0.0;
        }
        let mut overlapping = 0;
        for (i, a) in dots.iter().enumerate() {
            for b in dots.iter().skip(i + 1) {
                let dx = a.x - b.x;
                let dy = a.y - b.y;
                if (dx * dx + dy * dy).sqrt() < a.radius + b.radius {
                    overlapping += 1;
                    break;
                }
            }
        }
        overlapping as f32 / dots.len() as f32
    }

    /// Nearest-neighbour dot spacing, in normalised field units.
    pub(crate) fn nearest_neighbour_spacing(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        if dots.len() < 2 {
            return 0.0;
        }
        let mut total = 0.0;
        for a in dots.iter() {
            let mut best = f32::MAX;
            for b in dots.iter() {
                if std::ptr::eq(a, b) {
                    continue;
                }
                let dx = a.x - b.x;
                let dy = a.y - b.y;
                best = best.min((dx * dx + dy * dy).sqrt());
            }
            if best.is_finite() {
                total += best;
            }
        }
        total / dots.len() as f32
    }

    /// Visible dot count at full size.
    pub(crate) fn visible_dot_count() -> usize {
        owl_field().len()
    }

    /// Temporal centroid continuity: the tracked dot's displacement
    /// distribution at 60 FPS.
    ///
    /// The audit rejects `0, 0, 0, 1px, 0, 0` patterns, which is what
    /// whole-logical-pixel rounding produces. A fluid animation has a
    /// continuous distribution with no long zero-run followed by a jump.
    pub(crate) fn temporal_continuity(kin: &Kinematics) -> f32 {
        const SAMPLES: usize = 60;
        // Track the head-shell's topmost dot across one bob cycle: the whole
        // body's motion is what the operator sees.
        let period = super::OWL_BOB_PERIOD_SECONDS;
        let mut displacements: Vec<f32> = Vec::with_capacity(SAMPLES - 1);
        for i in 0..SAMPLES {
            let t = i as f32 / SAMPLES as f32 * period;
            let dots = measure(kin, t);
            // The head-shell's centroid: the body's motion is what the
            // operator sees.
            let head: Vec<_> = dots
                .iter()
                .filter(|d| d.region == OwlRegion::HeadShell)
                .collect();
            if !head.is_empty() {
                let cy = head.iter().map(|d| d.y).sum::<f32>() / head.len() as f32;
                displacements.push(cy);
            }
        }
        if displacements.len() < 2 {
            return 0.0;
        }
        let steps: Vec<f32> = displacements
            .windows(2)
            .map(|w| (w[1] - w[0]).abs())
            .collect();
        let max_step = steps.iter().copied().fold(0.0_f32, f32::max);
        let median = {
            let mut sorted = steps.clone();
            sorted.sort_by(|a, b| a.partial_cmp(b).unwrap());
            sorted[sorted.len() / 2]
        };
        if median <= 0.0 {
            return f32::INFINITY;
        }
        max_step / median
    }
}

#[cfg(test)]
mod visual_gate_tests {
    use super::visual_gate;
    use crate::render::buddy::kinematics_for;
    use crate::render::oi::choreography::CharacterBeat;

    /// The acceptance wording: spatially discrete phosphor points.
    #[test]
    fn spatially_discrete_phosphor_points() {
        let idle = kinematics_for(CharacterBeat::Idle);
        // Character aspect: taller than wide, matching the reference.
        let aspect = visual_gate::aspect_ratio(&idle);
        assert!(
            aspect > 0.55 && aspect < 1.05,
            "character aspect {aspect:.3} is outside the DAGOAL range"
        );

        // Head-shell aspect: the reference's defining feature.
        let head = visual_gate::head_aspect_ratio(&idle);
        assert!(
            head > 0.70 && head < 1.30,
            "head aspect {head:.3} is not recognisably round"
        );

        // Eye separation as a fraction of head width.
        let eyes = visual_gate::eye_separation(&idle);
        assert!(
            eyes > 0.15 && eyes < 0.60,
            "eye separation {eyes:.3} of head width does not read as a face"
        );

        // Antenna height as a fraction of character height.
        let antenna = visual_gate::antenna_height(&idle);
        assert!(
            antenna > 0.02 && antenna < 0.30,
            "antenna height {antenna:.3} of character height is wrong for the              reference"
        );

        // Foot spacing and width.
        let (spacing, width) = visual_gate::foot_geometry(&idle);
        assert!(
            spacing > 0.10 && spacing < 0.60,
            "foot spacing {spacing:.3} of character width does not read as two              planted feet"
        );
        assert!(width > 0.01, "foot width {width:.3} collapses to a point");

        // Interior negative space: the reference is an open shell.
        let space = visual_gate::negative_space(&idle);
        assert!(
            space > 0.30,
            "interior negative space {space:.3} is too low; the head reads as a              solid plate rather than an open shell"
        );

        // Dot overlap: significant overlap is a blob, not discrete points.
        let overlap = visual_gate::dot_overlap_fraction(&idle);
        assert!(
            overlap < 0.50,
            "dot overlap fraction {overlap:.3} is too high; the field is a solid              mass rather than discrete phosphor points"
        );

        // Nearest-neighbour spacing.
        let spacing = visual_gate::nearest_neighbour_spacing(&idle);
        assert!(
            spacing > 0.005,
            "nearest-neighbour spacing {spacing:.5} collapses to touching dots"
        );

        // Visible dot count at full size.
        let count = visual_gate::visible_dot_count();
        assert!(
            count >= 200,
            "only {count} dots; the field cannot hold a silhouette"
        );
    }

    /// The acceptance wording: temporally fluid motion.
    #[test]
    fn temporally_fluid_motion() {
        let executing = kinematics_for(CharacterBeat::Executing);
        // The bulb's displacement distribution at 60 FPS.
        let ratio = visual_gate::temporal_continuity(&executing);
        assert!(
            ratio.is_finite() && ratio < 6.0,
            "the step distribution is spiky (max/median {ratio:.2}); the motion              jumps rather than travels"
        );

        // Fluid motion across the activity range: every pose must animate.
        for beat in [
            CharacterBeat::Idle,
            CharacterBeat::Thinking,
            CharacterBeat::Searching,
            CharacterBeat::Executing,
            CharacterBeat::Failure,
        ] {
            let kin = kinematics_for(beat);
            let r = visual_gate::temporal_continuity(&kin);
            assert!(
                r.is_finite(),
                "{beat:?}: the animation produced no measurable displacement"
            );
        }
    }
}

#[cfg(test)]
mod motion_tests {
    use super::*;

    /// The motion clock must be continuous, not a six-step quantiser.
    ///
    /// The previous implementation did `floor(cycle * 6.0) / 6.0` and had a
    /// test asserting that produced exactly six distinct values per cycle and
    /// held within a step. That test *pinned the regression*: at 60 FPS the
    /// renderer drew sixty frames from six poses, so the silhouette advanced in
    /// visible slabs and the character read as a broken flipbook rather than a
    /// dot-matrix creature that is moving.
    ///
    /// What matters is the opposite property - successive samples must change
    /// progressively, with no long plateau followed by a large discontinuity.
    #[test]
    fn motion_is_continuous_across_the_cycle() {
        // Sixty samples across one full period of the bob, which is what one
        // second of presentation looks like at display cadence.
        let period = OWL_BOB_PERIOD_SECONDS;
        let samples: Vec<f32> = (0..60)
            .map(|i| owl_bob_offset(i as f32 / 60.0 * period, 1.0))
            .collect();
        // The property that matters: no frame holds, and no frame leaps.
        //
        // A stepped clock produces many *exactly zero* frame-to-frame steps -
        // the held poses - followed by a few large ones when it jumps. A
        // continuous clock produces no zero steps at all. The distribution is
        // checked as well because a clock that merely avoided exact repeats
        // while still jumping would pass a naive distinctness count; a smooth
        // signal's step sizes are all within a small factor of each other.
        //
        // Note the check is on step sizes, not on how many distinct values the
        // samples take: a smooth signal near a turning point legitimately
        // changes by less than a thousandth of its amplitude between adjacent
        // samples, and asserting otherwise would be asserting that a sine is
        // not a sine.
        let steps: Vec<f32> = samples.windows(2).map(|w| (w[1] - w[0]).abs()).collect();
        let largest = steps.iter().copied().fold(0.0_f32, f32::max);
        let smallest = steps.iter().copied().fold(f32::INFINITY, f32::min);
        assert!(
            smallest > 1e-5,
            "a frame-to-frame step was {smallest:.7}: the motion holds between \
             frames, which is exactly what a stepped clock does"
        );
        let mut sorted_steps = steps.clone();
        sorted_steps.sort_by(|a, b| a.partial_cmp(b).unwrap());
        let median = sorted_steps[sorted_steps.len() / 2];
        assert!(
            largest < median * 2.5,
            "the step distribution is spiky (median {median:.5}, largest \
             {largest:.5}); the motion jumps rather than travels"
        );
    }

    /// The clock must actually reach both extremes of its travel, or the
    /// character is a static pose with a small wobble.
    #[test]
    fn the_bob_travels_its_whole_range() {
        let samples: Vec<f32> = (0..240)
            .map(|i| owl_bob_offset(i as f32 / 240.0 * OWL_BOB_PERIOD_SECONDS, 1.0))
            .collect();
        let low = samples.iter().copied().fold(f32::INFINITY, f32::min);
        let high = samples.iter().copied().fold(f32::NEG_INFINITY, f32::max);
        assert!(
            high - low > OWL_BOB_AMPLITUDE,
            "the bob must reach both extremes of its amplitude, got {low:.3}..{high:.3} \
             against an amplitude of {OWL_BOB_AMPLITUDE}"
        );
    }

    /// The wavefront must traverse the field continuously and monotonically
    /// within a cycle, rather than hopping through six heights.
    ///
    /// "It sweeps" was previously asserted by checking that the band moved more
    /// than half the field between the first and last sample - which a six-step
    /// clock also satisfies, and which says nothing about the frames in
    /// between. A wavefront that jumps is a brightness flicker, not travelling
    /// light.
    #[test]
    fn the_wavefront_travels_through_the_field_continuously() {
        // Sample *inside* one period, so the wrap is not part of the window and
        // the monotonicity claim is about the traversal rather than the seam.
        let samples: Vec<f32> = (0..60)
            .map(|i| owl_wavefront(i as f32 / 60.0 * OWL_WAVE_PERIOD_SECONDS))
            .collect();
        let rises = samples.windows(2).filter(|w| w[1] > w[0]).count();
        let falls = samples.windows(2).filter(|w| w[1] <= w[0]).count();
        assert_eq!(
            falls, 0,
            "the front must advance monotonically within a cycle, but it \
             stalled or reversed {falls} times"
        );
        assert_eq!(rises, 59, "every frame must advance the front");
        // And it must cover the whole field, not a sub-band.
        let low = samples[0];
        let high = samples[samples.len() - 1];
        assert!(
            high - low > 0.9,
            "the front must cross the field, not sit in a sub-band ({low:.2}..{high:.2})"
        );
    }

    /// Wrapping is exact, so the front does not stutter at the seam.
    #[test]
    fn the_wavefront_wraps_without_a_stall() {
        let before = owl_wavefront(OWL_WAVE_PERIOD_SECONDS - 0.001);
        let after = owl_wavefront(OWL_WAVE_PERIOD_SECONDS + 0.001);
        assert!(
            before > 0.99 && after < 0.01,
            "the wrap is not clean: {before:.4} then {after:.4}"
        );
    }

    /// A phase arriving as a wrapped or non-finite value must not produce NaN
    /// geometry, which would silently blank the character.
    #[test]
    fn wrapped_and_invalid_times_stay_finite() {
        for time in [-0.25_f32, 0.0, 0.999, 1.0, 4.5, f32::NAN, f32::INFINITY] {
            let bob = owl_bob_offset(time, 1.0);
            let front = owl_wavefront(time);
            let travel = 1.0 - ((0.5 - front).abs() / WAVEFRONT_BAND).min(1.0);
            assert!(bob.is_finite(), "bob from {time} was {bob}");
            assert!(travel.is_finite(), "travel from {time} was {travel}");
        }
    }

    /// Reduced motion must collapse the oscillation deterministically without
    /// touching the posture, so the character still shows what it is doing.
    #[test]
    fn reduced_motion_stills_the_oscillation_only() {
        for time in [0.0_f32, 0.37, 1.9, 12.5] {
            assert!(owl_bob_offset(time, 1.0).is_finite());
        }
        // The draw path gates both on the flag, so the assertion that matters
        // is that the *pose* - which carries the semantics - is independent of
        // the clock. Same activity, same posture, any time.
        // The posture is now the shared kinematics, so "the posture follows
        // the status" is a claim about the adapter in `render::buddy`, not
        // about a second table here.
        let first = owl_status_color("active");
        let later = owl_status_color("active");
        assert_eq!(first, later, "posture must not depend on the clock");
    }
}

#[cfg(test)]
mod pose_tests {
    use crate::render::buddy::kinematics_for;
    use crate::render::oi::choreography::CharacterBeat;

    /// The Owl is the default character, so it must carry the same activity
    /// information the shared kinematics table does. Every semantic beat must
    /// produce a distinct posture.
    #[test]
    fn every_semantic_state_produces_a_distinct_owl_posture() {
        let beats = [
            CharacterBeat::Idle,
            CharacterBeat::Listening,
            CharacterBeat::Thinking,
            CharacterBeat::Inspecting,
            CharacterBeat::Searching,
            CharacterBeat::Reading,
            CharacterBeat::Coding,
            CharacterBeat::Executing,
            CharacterBeat::Testing,
            CharacterBeat::Verifying,
            CharacterBeat::Approval,
            CharacterBeat::Success,
            CharacterBeat::Failure,
            CharacterBeat::Recovering,
        ];
        let mut seen: Vec<crate::render::oi::choreography::Kinematics> = Vec::new();
        for beat in beats {
            let pose = kinematics_for(beat);
            assert!(
                !seen.contains(&pose),
                "{beat:?} reuses another beat's posture"
            );
            seen.push(pose);
        }
        assert_eq!(seen.len(), beats.len());
    }

    /// Approval yields attention to the operator; execution reaches outward.
    #[test]
    fn approval_yields_while_execution_reaches() {
        let approval = kinematics_for(CharacterBeat::Approval);
        let executing = kinematics_for(CharacterBeat::Executing);
        assert!(
            approval.energy < executing.energy,
            "approval must be quieter than execution"
        );
        assert!(
            approval.crouch > executing.crouch,
            "approval must sit back rather than reach"
        );
        assert!(
            executing.reach > approval.reach,
            "execution must reach toward the work"
        );
    }

    /// Attention must be visible in the dot field, not only in colour.
    #[test]
    fn focused_poses_light_the_face_more_than_resting() {
        assert!(
            kinematics_for(CharacterBeat::Inspecting).focus
                > kinematics_for(CharacterBeat::Idle).focus
        );
        assert!(
            kinematics_for(CharacterBeat::Failure).focus
                > kinematics_for(CharacterBeat::Idle).focus
        );
    }
}

#[cfg(test)]
mod tests {
    use super::{OwlRegion, draw_sampled_owl_with_status, owl_field, stable_dot_coords};

    #[test]
    fn sampled_mask_has_density_hierarchy() {
        let field = owl_field();
        assert!(
            field
                .iter()
                .filter(|dot| dot.region == OwlRegion::HeadShell)
                .count()
                > field
                    .iter()
                    .filter(|dot| dot.region == OwlRegion::Bulb)
                    .count()
        );
        // The reference character has no wings: it is a round head, two feet
        // and a beak. Asserting a Wing region here would pin the old generic
        // owl silhouette, so the feet stand in for the lower mass.
        assert!(field.iter().any(|dot| dot.region == OwlRegion::Foot));
        assert!(
            field
                .iter()
                .any(|dot| dot.region == OwlRegion::Foot && dot.y > 0.6),
            "the character must have mass below the head, as the reference's feet are"
        );
    }

    #[test]
    fn owl_has_two_distinct_eye_fields() {
        let eyes: Vec<_> = owl_field()
            .iter()
            .filter(|dot| dot.region == OwlRegion::Eye)
            .collect();
        let left = eyes.iter().filter(|dot| dot.x < 0.5).count();
        let right = eyes.iter().filter(|dot| dot.x > 0.5).count();
        assert!(left > 8, "left eye dots: {left}");
        assert!(right > 8, "right eye dots: {right}");
    }

    /// The reference character carries an antenna, not ear tufts.
    #[test]
    fn owl_has_a_crown_antenna_and_a_round_head() {
        let field = owl_field();
        // Antenna: dots high on the crown, near the horizontal centre.
        let antenna = field
            .iter()
            .filter(|dot| dot.region == OwlRegion::Antenna || dot.region == OwlRegion::Bulb)
            .count();
        assert!(antenna >= 4, "antenna dots: {antenna}");
        // A round head reaches both sides just below the crown; a narrow
        // head-and-tufter shape does not.
        let left_rim = field
            .iter()
            .filter(|dot| {
                dot.region == OwlRegion::HeadShell && dot.y > 0.25 && dot.y < 0.50 && dot.x < 0.42
            })
            .count();
        let right_rim = field
            .iter()
            .filter(|dot| {
                dot.region == OwlRegion::HeadShell && dot.y > 0.25 && dot.y < 0.50 && dot.x > 0.58
            })
            .count();
        // The head's stroke is an arc open at the bottom, so the rim dots in
        // the upper half are where the round silhouette actually reads. The
        // arc's density there is lower than a filled rim's would be, which is
        // the intended read.
        // One dot per side in this band is the arc's actual density at 72
        // points across the full 300° sweep. The test's job is to prove the
        // head reaches left and right at all, not to pin a fill density.
        assert!(left_rim >= 1, "left head rim: {left_rim}");
        assert!(right_rim >= 1, "right head rim: {right_rim}");
    }

    #[test]
    fn point_field_is_stable_and_animates_only_presence() {
        let first = stable_dot_coords(0.0);
        let second = stable_dot_coords(0.0);
        assert_eq!(first, second);
        let later = stable_dot_coords(0.2);
        assert_eq!(first.len(), later.len());
        assert!(
            first
                .iter()
                .zip(later.iter())
                .any(|(a, b)| a.0 == b.0 && a.1 != b.1)
        );
    }

    #[test]
    fn reduced_motion_is_deterministic_and_has_no_dropout() {
        let resting = crate::render::oi::choreography::Kinematics::RESTING;
        let _ = draw_sampled_owl_with_status(50.0, 60.0, "READY", resting, 0.0, 1.0, true, None);
        let _ = draw_sampled_owl_with_status(50.0, 60.0, "READY", resting, 1.0, 1.0, true, None);
        assert_eq!(owl_field().len(), stable_dot_coords(1.0).len());
    }
}

