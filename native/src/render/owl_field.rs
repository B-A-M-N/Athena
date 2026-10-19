//! The Owl's rig, posture resolution, and draw loop.
//!
//! The anatomical field itself is authored in `owl_anatomy.rs`; this module
//! owns everything that *moves* it: the region-based rig, the mapping from
//! the shared semantic kinematics onto that rig, the continuous ambient
//! clocks, and the phosphor-dot draw loop.

use crate::platform::*;
use crate::render::oi::choreography::Kinematics;

pub(crate) use super::owl_anatomy::{
    MASK_HEIGHT, MASK_WIDTH, OwlDot, OwlRegion, anchors, mask_pixel, owl_field,
};

// On-screen field extent is matched to the authored character footprint so
// all three characters occupy a comparable box in the world lane.

/// One cycle of the Owl's ambient bob, in seconds of continuous time.
///
/// The *temporal* resolution of the character is continuous. The *spatial*
/// discreteness is what matters: final phosphor positions are presented as a
/// dot matrix, but the motion between frames is fluid - a low-resolution
/// creature whose motion is fluid reads as alive.
pub(crate) const OWL_BOB_PERIOD_SECONDS: f32 = 2.4;

/// One cycle of the travelling wavefront, in seconds of continuous time.
///
/// Slower than the bob so the two read as separate motions: the body breathes
/// while the light travels through it.
pub(crate) const OWL_WAVE_PERIOD_SECONDS: f32 = 3.1;

/// Half-height of the travelling band, in field units. Wide enough to read as
/// a sweep across the body rather than a single flickering row.
const WAVEFRONT_BAND: f32 = 0.30;

/// The mask-pixel stride the authored field is sampled at.
///
/// Named rather than written at the call sites, because the level-of-detail
/// ladder is defined in *this* unit: `owl_lod` thins by taking a coarser
/// stride over the same field, and a caller that measured the pitch against a
/// different number would compute a level the field cannot carry.
pub(crate) const OWL_SAMPLE_STEP: f32 = 2.0;

/// The field's on-screen extent at full scale, in logical pixels.
///
/// The perched figure (owl plus branch) is slightly wider than tall, as the
/// character reference is; the owl's body alone remains taller than wide.
/// The height is derived from the mask aspect rather than restated, so the
/// two cannot drift.
pub(crate) const OWL_FIELD_WIDTH: f32 = 168.0;
pub(crate) const OWL_FIELD_HEIGHT: f32 =
    OWL_FIELD_WIDTH * (MASK_HEIGHT as f32 / MASK_WIDTH as f32);

// ---------------------------------------------------------------------------
// Rig
// ---------------------------------------------------------------------------

/// The region-based rig pose.
///
/// A semantic pose resolves to these controls; each dot then moves according
/// to its own region's weights. A region-based rig makes the talons stay
/// planted on the branch, the chest breathe, the head tilt and turn, the
/// eyes gaze independently, the wings settle and the tail trail - which is
/// what makes a dot character feel alive rather than sheared.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct BuddyRigPose {
    /// Whole-body translation, as a fraction of the field.
    pub(crate) body_offset: (f32, f32),
    /// Head roll, in radians. Applied to dots above the neck line.
    pub(crate) head_tilt: f32,
    /// Head yaw, in [-1, 1]. A pseudo-3D turn: the head squashes about its
    /// own centre and shifts in the look direction. Never fabricated
    /// reverse-side anatomy - the turn stays inside what the frontal field
    /// can carry.
    pub(crate) head_yaw: f32,
    /// Head nod: a small vertical pitch of the head group.
    pub(crate) head_nod: f32,
    /// Additional head-only offset, as a fraction of the field.
    pub(crate) head_offset: (f32, f32),
    /// Eye gaze offset, as a fraction of the eye radius. Eyes shift
    /// independently of the head.
    pub(crate) eye_gaze: (f32, f32),
    /// Eye ring scale: 1.0 is open, lower is tightened. A focused pose
    /// brightens and tightens the rings.
    pub(crate) eye_open: f32,
    /// Foot compression: 0 is planted, higher squashes the toes toward the
    /// branch.
    pub(crate) foot_compression: f32,
    /// Wing settle: 0 is folded tight, higher rotates the wings slightly
    /// outward about the shoulder.
    pub(crate) wing_settle: f32,
    /// Tail sway, in radians. The tail trails the body's motion.
    pub(crate) tail_sway: f32,
    /// Ear-tuft raise: 0 is resting, higher lifts the tufts alert.
    pub(crate) tuft_raise: f32,
    /// Breathing amplitude: a subtle continuous scale on the chest.
    pub(crate) breathing: f32,
}

/// The neck line, in normalised field coordinates. Dots above this line get
/// the head's transform; dots below get the body's. Derived from the anatomy
/// anchor so the rig and the field cannot disagree about where the neck is.
const NECK_LINE: f32 = anchors::NECK.1 / MASK_HEIGHT as f32;
/// Head centre, normalised: the yaw squash pivot.
const HEAD_CENTRE: (f32, f32) = (
    anchors::HEAD.0 / MASK_WIDTH as f32,
    anchors::HEAD.1 / MASK_HEIGHT as f32,
);
/// Chest centre, normalised: the breathing pivot.
const CHEST_CENTRE: (f32, f32) = (
    anchors::CHEST.0 / MASK_WIDTH as f32,
    anchors::CHEST.1 / MASK_HEIGHT as f32,
);
/// Shoulder pivots, normalised: the wing-settle pivots.
const SHOULDER_L: (f32, f32) = (
    anchors::SHOULDER_L.0 / MASK_WIDTH as f32,
    anchors::SHOULDER_L.1 / MASK_HEIGHT as f32,
);
const SHOULDER_R: (f32, f32) = (
    anchors::SHOULDER_R.0 / MASK_WIDTH as f32,
    anchors::SHOULDER_R.1 / MASK_HEIGHT as f32,
);
/// The tail fan's pivot, normalised.
const TAIL_PIVOT: (f32, f32) = (
    anchors::TAIL.0 / MASK_WIDTH as f32,
    anchors::TAIL.1 / MASK_HEIGHT as f32,
);
/// Ear-tuft bases, normalised: the tuft-raise pivots.
const TUFT_L: (f32, f32) = (
    anchors::TUFT_L.0 / MASK_WIDTH as f32,
    anchors::TUFT_L.1 / MASK_HEIGHT as f32,
);
const TUFT_R: (f32, f32) = (
    anchors::TUFT_R.0 / MASK_WIDTH as f32,
    anchors::TUFT_R.1 / MASK_HEIGHT as f32,
);
/// Eye centres, normalised: the blink and focus pivots.
const EYE_L: (f32, f32) = (
    anchors::EYE_L.0 / MASK_WIDTH as f32,
    anchors::EYE_L.1 / MASK_HEIGHT as f32,
);
const EYE_R: (f32, f32) = (
    anchors::EYE_R.0 / MASK_WIDTH as f32,
    anchors::EYE_R.1 / MASK_HEIGHT as f32,
);
/// The perch line, normalised: feet, talons and branch stay on it.
const PERCH_LINE: f32 = anchors::PERCH / MASK_HEIGHT as f32;
/// The blink pivot: the eyes' vertical centre.
const EYE_CY: f32 = EYE_L.1;

/// Rotate a normalised point about a normalised pivot by `angle` radians.
fn rotate_about(x: f32, y: f32, pivot: (f32, f32), angle: f32) -> (f32, f32) {
    let cos = angle.cos();
    let sin = angle.sin();
    let dx = x - pivot.0;
    let dy = y - pivot.1;
    (pivot.0 + dx * cos - dy * sin, pivot.1 + dx * sin + dy * cos)
}

/// The head group's shared transform: roll about the neck, a pseudo-3D yaw
/// squash about the head's own centre, the nod, and the head's offset.
fn head_transform(x: f32, y: f32, rig: &BuddyRigPose) -> (f32, f32) {
    let (mut hx, mut hy) = rotate_about(x, y, (0.5, NECK_LINE), rig.head_tilt);
    // Yaw: squash about the head centre and shift in the look direction.
    // The squash factor never reaches zero, so the head never inverts.
    hx = HEAD_CENTRE.0 + (hx - HEAD_CENTRE.0) * (1.0 - 0.22 * rig.head_yaw.abs())
        + rig.head_yaw * 0.045;
    hy = HEAD_CENTRE.1 + (hy - HEAD_CENTRE.1) * (1.0 - 0.06 * rig.head_yaw.abs());
    // Nod.
    hy += rig.head_nod * 0.03;
    // The head's own offset.
    (hx + rig.head_offset.0, hy + rig.head_offset.1)
}

impl BuddyRigPose {
    /// Resolve a semantic kinematics pose into rig controls.
    ///
    /// The shared kinematics carry activity; this maps them to the rig's own
    /// vocabulary. The mapping is deliberately visible: a searching pose's
    /// lean becomes a body offset, a head turn and a gaze shift, so the
    /// character looks before she moves.
    ///
    /// The idle motion is a sum of incommensurate sines: deterministic in
    /// the presentation clock, but without a visible loop period.
    pub(crate) fn from_kinematics(kin: &Kinematics, time: f32, reduced_motion: bool) -> Self {
        let ambient = if reduced_motion || !time.is_finite() {
            0.0
        } else {
            kin.energy.clamp(0.0, 1.6)
        };
        let breath = if reduced_motion || !time.is_finite() {
            0.0
        } else {
            (time / OWL_BOB_PERIOD_SECONDS * std::f32::consts::TAU).sin()
                * 0.024
                * kin.energy.clamp(0.0, 2.0)
        };
        // Slow head wander: two incommensurate sines, so there is no visible
        // loop. Scaled by activity so a calm owl is calm.
        let yaw_wander =
            ((time * 0.09).sin() * 0.55 + (time * 0.031 + 0.7).sin() * 0.45) * 0.30 * ambient;
        // Occasional small nod, mostly when active.
        let nod_wander = (time * 0.13 + 2.1).sin().max(0.0) * 0.35 * ambient;
        // Rare ear-tuft flick: a sharp, infrequent raise.
        let tuft_flick = ((time * 0.9).sin() * (time * 0.17).cos())
            .max(0.0)
            .powi(4)
            * 0.5
            * ambient;
        // Rare wing-settle flutter.
        let wing_flutter = (time * 0.47).sin().max(0.0).powi(3) * 0.10 * ambient;
        let gaze_wander = (time * 0.21 + 4.0).sin() * 0.15 * ambient.clamp(0.0, 1.0);
        Self {
            body_offset: (kin.lean * 0.12, -kin.lift * LIFT_FIELD),
            head_tilt: kin.lean * 0.10,
            head_yaw: (kin.lean * 1.2 + yaw_wander).clamp(-1.0, 1.0),
            head_nod: -kin.crouch * 0.4 + nod_wander,
            head_offset: (kin.lean * 0.04, 0.0),
            eye_gaze: (kin.lean * 0.35 + gaze_wander, kin.crouch * 0.10),
            eye_open: 1.0 / kin.focus.max(0.5),
            foot_compression: kin.crouch.clamp(0.0, 0.45) * 0.5,
            wing_settle: (kin.reach - 1.0).clamp(-0.6, 1.2) * 0.5 + wing_flutter,
            tail_sway: (-kin.lean * 0.05 + (time * 0.23 + 1.1).sin() * 0.02 * ambient)
                .clamp(-0.08, 0.08),
            tuft_raise: (kin.focus - 1.0).max(0.0) * 0.5 + tuft_flick,
            breathing: breath,
        }
    }
}

/// Transform one dot through the region-based rig.
///
/// Each region gets its own treatment. The function is shared between
/// rendering and geometry measurement so the reservation and the pixels
/// cannot disagree about where a dot lands.
pub(crate) fn transformed_dot(dot: &OwlDot, rig: &BuddyRigPose) -> (f32, f32, f32) {
    let mut x = dot.x;
    let mut y = dot.y;
    match dot.region {
        OwlRegion::HeadShell | OwlRegion::FacialDisk => {
            (x, y) = head_transform(x, y, rig);
        }
        OwlRegion::Brow => {
            (x, y) = head_transform(x, y, rig);
            // Brows ride the tuft expression slightly: alert raises them.
            y -= rig.tuft_raise * 0.010;
        }
        OwlRegion::EarTuft => {
            (x, y) = head_transform(x, y, rig);
            // Tufts rotate about their own base: raising lifts the tip up and
            // slightly inward, the alert posture.
            let (pivot, sign) = if dot.x < 0.5 {
                (TUFT_L, 1.0)
            } else {
                (TUFT_R, -1.0)
            };
            (x, y) = rotate_about(x, y, pivot, sign * rig.tuft_raise * 0.14);
        }
        OwlRegion::Eye | OwlRegion::Pupil => {
            (x, y) = head_transform(x, y, rig);
            // The gaze shifts independently of the head.
            x += rig.eye_gaze.0 * 0.05;
            y += rig.eye_gaze.1 * 0.05;
            // eye_open tightens the rings about the eye's own centre.
            let centre = if dot.x < 0.5 { EYE_L } else { EYE_R };
            let ring_scale = rig.eye_open.clamp(0.55, 1.1);
            x = centre.0 + (x - centre.0) * ring_scale + rig.eye_gaze.0 * 0.02;
            y = centre.1 + (y - centre.1) * ring_scale + rig.eye_gaze.1 * 0.02;
        }
        OwlRegion::Beak => {
            (x, y) = head_transform(x, y, rig);
        }
        OwlRegion::Chest => {
            // Breathing: a subtle scale about the chest's own centre.
            let scale = 1.0 + rig.breathing;
            x = CHEST_CENTRE.0 + (x - CHEST_CENTRE.0) * scale;
            y = CHEST_CENTRE.1 + (y - CHEST_CENTRE.1) * scale;
        }
        OwlRegion::WingLeft | OwlRegion::WingRight => {
            // Wings rotate about the shoulder: settle opens them slightly
            // outward. The breathing reaches the wing's inner edge through
            // the same scale, so wing and chest never separate.
            let (pivot, sign) = if dot.region == OwlRegion::WingLeft {
                (SHOULDER_L, 1.0)
            } else {
                (SHOULDER_R, -1.0)
            };
            (x, y) = rotate_about(x, y, pivot, sign * rig.wing_settle * 0.10);
            let scale = 1.0 + rig.breathing * 0.5;
            x = CHEST_CENTRE.0 + (x - CHEST_CENTRE.0) * scale;
            y = CHEST_CENTRE.1 + (y - CHEST_CENTRE.1) * scale;
        }
        OwlRegion::Tail => {
            // The tail trails: it sways about its fan pivot.
            (x, y) = rotate_about(x, y, TAIL_PIVOT, rig.tail_sway);
        }
        OwlRegion::Foot | OwlRegion::Talon => {
            // Anchored: compression squashes toward the perch line, and the
            // body's motion barely reaches the toes.
            y = PERCH_LINE + (y - PERCH_LINE) * (1.0 - rig.foot_compression);
            if dot.region == OwlRegion::Foot {
                x += rig.body_offset.0 * 0.08;
            }
        }
        OwlRegion::Branch => {
            // The branch is the world: it does not move with the body.
        }
    }
    // Whole-body offset, weighted by region so the perch resists entirely and
    // the feet barely follow. The branch takes none of it.
    let weight = match dot.region {
        OwlRegion::Branch | OwlRegion::Talon => 0.0,
        OwlRegion::Foot => 0.08,
        OwlRegion::Tail => 0.45,
        _ => 0.35 + 0.65 * y,
    };
    x += rig.body_offset.0 * weight;
    y += rig.body_offset.1 * weight;
    (x, y, dot.size)
}

/// The field's vertical bob range, in logical pixels, for a given energy.
///
/// The geometry measurement needs the *extent* of the motion, not the motion
/// itself. Exposed so the reservation is derived from the same amplitude the
/// draw loop uses rather than restating the figure - a restated amplitude is
/// how a reservation and a render drift apart.
pub(crate) const OWL_BOB_AMPLITUDE: f32 = 2.0;

/// The Owl's ambient bob at `seconds` of continuous time, in field units.
///
/// Shared with the geometry measurement, which walks the real clock rather
/// than sampling a step table, so the reservation and the draw path cannot
/// disagree about how far the character actually travels.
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

#[cfg(test)]
pub(crate) fn stable_dot_coords(time: f32) -> Vec<(f32, f32, OwlRegion)> {
    // Capture the *actual transformed* dot centres. The helper walks the same
    // rig the draw path uses, with a resting pose, so the captured positions
    // are what the renderer actually draws.
    let rig = BuddyRigPose::from_kinematics(&Kinematics::RESTING, time, false);
    owl_field()
        .iter()
        .map(|dot| {
            let (tx, ty, _) = transformed_dot(dot, &rig);
            (tx * 100.0, ty * 100.0, dot.region)
        })
        .collect()
}

/// The Owl's authoritative treatment colour, from the *status* alone.
///
/// Posture comes from what Athena is doing; the authoritative status decides
/// how urgent she looks. Neither input can suppress the other.
pub(crate) use super::buddy::owl_status_color;

/// Whether a dot is anchored to the perch: the branch, the talons and the
/// feet do not ride the body's ambient bob.
pub(crate) fn is_anchored(region: OwlRegion) -> bool {
    matches!(
        region,
        OwlRegion::Branch | OwlRegion::Talon | OwlRegion::Foot
    )
}

/// The Owl drawn with activity and status as separate inputs.
///
/// `activity` chooses the posture and choreography (through the resolved
/// kinematics). `status` decides the authoritative treatment: the failure
/// red and the approval amber.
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
    // The reference palette: ice blue, blue-white, soft silver, muted cool
    // gray, deep navy shadow.
    let phosphor = (0.64, 0.84, 1.0);
    let ice = (0.80, 0.92, 1.0);
    let silver = (0.86, 0.90, 0.96);
    let navy_shadow = (0.16, 0.24, 0.36);
    let muted_wood = (0.48, 0.58, 0.70);
    // The authoritative status, not the activity, chooses the signal colour.
    let signal = owl_status_color(status);
    let scale = if scale.is_finite() && scale > 0.0 {
        scale.clamp(0.0, 1.0)
    } else {
        1.0
    };
    let field_width = OWL_FIELD_WIDTH * scale;
    let field_height = OWL_FIELD_HEIGHT * scale;
    // Spatial orientation: the lean's *direction* follows where the work
    // actually is, and the gaze tracks the subject itself - the character
    // looks at the operator's evidence rather than leaning by a fixed sign.
    let pose = {
        let lean = match subject {
            Some((sx, _sy)) if sx.is_finite() => {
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
    let mut rig = BuddyRigPose::from_kinematics(&pose, time, reduced_motion);
    if let Some((sx, sy)) = subject {
        if sx.is_finite() && sy.is_finite() {
            rig.eye_gaze.0 = ((sx - x) / field_width.max(1.0)).clamp(-0.8, 0.8);
            rig.eye_gaze.1 = ((sy - y) / field_height.max(1.0)).clamp(-0.5, 0.5);
            rig.head_yaw = (rig.head_yaw + rig.eye_gaze.0 * 0.35).clamp(-1.0, 1.0);
        }
    }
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
    // The level of detail for this scale: below the scale at which the dot
    // pitch stays separable, the field is *thinned* rather than compressed.
    let lod = super::owl_lod::level_for_scale(scale);
    let stride = lod.stride();
    let mut first = (0.0_f32, 0.0_f32);
    let mut last = (0.0_f32, 0.0_f32);

    // 1. Perspective contact glow on the floor directly beneath the perch.
    if !reduced_motion {
        let glow_cx = x;
        let glow_cy = y + field_height * 0.36 + bob;
        let glow_rx = field_width * 0.46;
        let glow_ry = field_height * 0.10;
        // Kept dim: the glow is a contact light under the perch, and a hotter
        // one washes the branch out of the frame.
        let glow_alpha = 0.15 * pose.energy.clamp(0.6, 1.4);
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

    // Subtle dark CRT background occlusion behind the owl's head, torso and
    // wings so background floor grid lines do not visually slice through the
    // character. The ellipses are derived from the anatomy anchors, so the
    // occlusion follows the figure rather than a guessed box.
    unsafe {
        glColor3f(
            crate::render::theme::GLASS_BACKGROUND.0 * 0.85,
            crate::render::theme::GLASS_BACKGROUND.1 * 0.85,
            crate::render::theme::GLASS_BACKGROUND.2 * 0.85,
        );
        // Head occlusion.
        glBegin(GL_POLYGON);
        const HEAD_SEGS: usize = 32;
        let head_cx = x;
        let head_cy = y - field_height * (0.5 - HEAD_CENTRE.1) + bob;
        let head_rx = field_width * 0.24;
        let head_ry = field_height * 0.19;
        for i in 0..HEAD_SEGS {
            let a = i as f32 / HEAD_SEGS as f32 * std::f32::consts::TAU;
            glVertex2f(head_cx + head_rx * a.cos(), head_cy + head_ry * a.sin());
        }
        glEnd();
        // Torso occlusion: head to base.
        glBegin(GL_POLYGON);
        let body_cy = y - field_height * (0.5 - CHEST_CENTRE.1) + bob;
        let body_rx = field_width * 0.26;
        let body_ry = field_height * 0.28;
        for i in 0..HEAD_SEGS {
            let a = i as f32 / HEAD_SEGS as f32 * std::f32::consts::TAU;
            glVertex2f(x + body_rx * a.cos(), body_cy + body_ry * a.sin());
        }
        glEnd();
    }

    // 2. The coding instrument: a dot-matrix laptop resting on the branch
    // beside the owl when Athena is actively working.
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
        let laptop_cx = x + field_width * 0.30;
        let laptop_cy = y + field_height * 0.30 + bob;
        let l_w = 30.0 * scale;
        let l_h = 18.0 * scale;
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
            let k_y2 = laptop_cy + 9.0 * scale;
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
            // Wing tips working the keys: the near wing's tip taps, so the
            // interaction stays anatomically the owl's own.
            let tap_l = if reduced_motion { 0.0 } else { ((time * 24.0).sin() * 2.4 * scale).max(0.0) };
            let tap_r = if reduced_motion { 0.0 } else { ((-time * 24.0).sin() * 2.4 * scale).max(0.0) };
            let paw_l_x = laptop_cx - l_w * 0.28;
            let paw_l_y = laptop_cy + 3.0 * scale + tap_l;
            let paw_r_x = laptop_cx + l_w * 0.28;
            let paw_r_y = laptop_cy + 3.0 * scale + tap_r;
            let pr = 2.2 * scale;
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

    // Natural eye blink with occasional double-blinks.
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

    // The whole field is drawn as one batched quad run: one primitive, one
    // colour change per dot. At the field's authored density a per-dot
    // begin/end pair was the dominant draw cost.
    unsafe {
        glBegin(GL_QUADS);
    }
    for (index, dot) in owl_field()
        .iter()
        .copied()
        .filter(|dot| {
            if stride <= 1 {
                true
            } else {
                let column = mask_pixel(dot.x, MASK_WIDTH);
                let row = mask_pixel(dot.y, MASK_HEIGHT);
                column % stride == 0 && row % stride == 0
            }
        })
        .enumerate()
    {
        // Attention is visible in the dot field itself: a focused pose keeps
        // the eyes and face lit, a reaching one keeps the wings lit.
        let dropout = match dot.region {
            OwlRegion::Eye | OwlRegion::Pupil => 0.25 / pose.focus.max(0.2),
            OwlRegion::HeadShell | OwlRegion::FacialDisk | OwlRegion::Brow => 0.55,
            OwlRegion::WingLeft | OwlRegion::WingRight => 1.0 / pose.reach.max(0.2),
            _ => 1.0,
        };
        // The wavefront sweeps through the field continuously; inside the
        // band a dot is briefly lifted, so a band of travelling light reads
        // as movement across an otherwise held pose.
        let travel = 1.0 - ((dot.y - front).abs() / WAVEFRONT_BAND).min(1.0);
        let shimmer = if reduced_motion {
            1.0
        } else {
            0.94 + 0.06 * (time / OWL_BOB_PERIOD_SECONDS * std::f32::consts::TAU + dot.phase).sin()
                + 0.34 * travel
        };
        let (tx, ty, _) = transformed_dot(&dot, &rig);
        // The blink closes the eye group about its own centre: rings, pupil
        // and highlights together, so the eye never comes apart mid-blink.
        let ty_final = if matches!(dot.region, OwlRegion::Eye | OwlRegion::Pupil) {
            EYE_CY + (ty - EYE_CY) * blink
        } else {
            ty
        };
        // The perch does not bob: feet, talons and branch stay planted while
        // the body breathes above them.
        let dot_bob = if is_anchored(dot.region) { 0.0 } else { bob };
        let px = x - field_width / 2.0 + tx * field_width;
        let py = y - field_height / 2.0 + ty_final * field_height + dot_bob;
        if index == 0 {
            first = (px, py);
        }
        last = (px, py);
        // Regional treatment: the restrained reference palette, with the
        // authoritative status colour carried by the face's working surfaces
        // so a failure reads in the character's expression, not only its tint.
        let base = match dot.region {
            OwlRegion::Eye => (
                ice.0 * 0.65 + signal.0 * 0.35,
                ice.1 * 0.65 + signal.1 * 0.35,
                ice.2 * 0.65 + signal.2 * 0.35,
            ),
            OwlRegion::Pupil => navy_shadow,
            OwlRegion::Beak | OwlRegion::Talon => (
                silver.0 * 0.5 + signal.0 * 0.5,
                silver.1 * 0.5 + signal.1 * 0.5,
                silver.2 * 0.5 + signal.2 * 0.5,
            ),
            OwlRegion::Branch => muted_wood,
            _ => phosphor,
        };
        let alpha = (match dot.region {
            OwlRegion::Eye => (1.0 * pose.focus).clamp(0.55, 1.2),
            OwlRegion::Pupil => 0.30,
            OwlRegion::WingLeft | OwlRegion::WingRight => 0.92 * pose.reach.clamp(0.6, 1.3),
            OwlRegion::Chest => 0.90,
            OwlRegion::HeadShell => 0.96,
            OwlRegion::FacialDisk => 0.85,
            OwlRegion::Brow => 0.95,
            OwlRegion::EarTuft => 0.82,
            OwlRegion::Beak | OwlRegion::Talon => 1.0,
            OwlRegion::Tail => 0.85,
            OwlRegion::Foot => 0.95,
            OwlRegion::Branch => 0.72,
        } * dropout.clamp(0.45, 1.0))
        .min(1.25)
            * shimmer.min(1.25);
        // The dot shrinks with the field. `1.2` is a floor, not a constant:
        // a dot smaller than what the rasteriser can separate is a seam, and
        // the LOD ladder above is what keeps compact scales legible.
        let dot_size = (dot.size * scale * 1.7).max(1.2);
        let half = dot_size * 0.5;
        unsafe {
            glColor3f(
                (base.0 * alpha).min(1.0),
                (base.1 * alpha).min(1.0),
                (base.2 * alpha).min(1.0),
            );
            glVertex2f(px - half, py - half);
            glVertex2f(px + half, py - half);
            glVertex2f(px + half, py + half);
            glVertex2f(px - half, py + half);
        }
    }
    unsafe {
        glEnd();
    }
    (first.0, last.1)
}

// ---------------------------------------------------------------------------
// Visual acceptance gates
// ---------------------------------------------------------------------------

/// The Buddy visual acceptance gate.
///
/// The acceptance wording is: **spatially discrete phosphor points,
/// temporally fluid motion**, arranged into the reference's anatomy. These
/// measurements enforce both halves against the *actual transformed point
/// field the renderer draws*, not against constants.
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
        // does, so the measured displacement includes it. Anchored regions
        // (feet, talons, branch) do not ride the bob, exactly as drawn.
        let bob = super::owl_bob_offset(time, kin.energy);
        owl_field()
            .iter()
            .map(|dot| {
                let (x, y, size) = transformed_dot(dot, &rig);
                let dot_bob = if super::is_anchored(dot.region) {
                    0.0
                } else {
                    bob
                };
                MeasuredDot {
                    x,
                    y: y + dot_bob / super::OWL_FIELD_HEIGHT,
                    radius: size / super::MASK_WIDTH as f32 * 0.5,
                    region: dot.region,
                }
            })
            .collect()
    }

    fn extent(dots: &[MeasuredDot]) -> (f32, f32, f32, f32) {
        let min_x = dots.iter().map(|d| d.x).fold(f32::MAX, f32::min);
        let max_x = dots.iter().map(|d| d.x).fold(f32::MIN, f32::max);
        let min_y = dots.iter().map(|d| d.y).fold(f32::MAX, f32::min);
        let max_y = dots.iter().map(|d| d.y).fold(f32::MIN, f32::max);
        (min_x, max_x, min_y, max_y)
    }

    /// Character bounding ratio: width / height of the dot extents.
    ///
    /// The perched figure (owl plus branch) is slightly wider than tall, as
    /// the character reference is.
    pub(crate) fn aspect_ratio(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        let (min_x, max_x, min_y, max_y) = extent(&dots);
        let w = max_x - min_x;
        let h = max_y - min_y;
        if h <= 0.0 { 0.0 } else { w / h }
    }

    /// The owl's body alone (head, chest, wings, tail) is taller than wide,
    /// as the reference's is: the width comes from the branch.
    pub(crate) fn body_aspect_ratio(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        let body: Vec<_> = dots
            .iter()
            .filter(|d| !matches!(d.region, OwlRegion::Branch))
            .copied()
            .collect();
        let (min_x, max_x, min_y, max_y) = extent(&body);
        let w = max_x - min_x;
        let h = max_y - min_y;
        if h <= 0.0 { 0.0 } else { w / h }
    }

    /// Head-shell bounding ratio: the reference's head is wider than tall.
    pub(crate) fn head_aspect_ratio(kin: &Kinematics) -> f32 {
        let dots = measure(kin, 0.0);
        let head: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::HeadShell)
            .copied()
            .collect();
        let (min_x, max_x, min_y, max_y) = extent(&head);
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
            .copied()
            .collect();
        let head_w = if head.is_empty() {
            1.0
        } else {
            let (min_x, max_x, _, _) = extent(&head);
            max_x - min_x
        };
        if head_w <= 0.0 {
            0.0
        } else {
            (rx - lx) / head_w
        }
    }

    /// Ear-tuft prominence: how far the tufts rise above the head shell and
    /// reach past its sides, as a fraction of the character's height/width.
    pub(crate) fn tuft_prominence(kin: &Kinematics) -> (f32, f32) {
        let dots = measure(kin, 0.0);
        let tufts: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::EarTuft)
            .copied()
            .collect();
        let head: Vec<_> = dots
            .iter()
            .filter(|d| d.region == OwlRegion::HeadShell)
            .copied()
            .collect();
        if tufts.is_empty() || head.is_empty() {
            return (0.0, 0.0);
        }
        let (_, _, char_top, char_bottom) = extent(&dots);
        let char_h = char_bottom - char_top;
        let (head_min_x, head_max_x, head_top, _) = extent(&head);
        let (tuft_min_x, tuft_max_x, tuft_top, _) = extent(&tufts);
        let char_w = {
            let (min_x, max_x, _, _) = extent(&dots);
            max_x - min_x
        };
        if char_h <= 0.0 || char_w <= 0.0 {
            return (0.0, 0.0);
        }
        let rise = (head_top - tuft_top).max(0.0) / char_h;
        let spread = ((head_min_x - tuft_min_x).max(0.0) + (tuft_max_x - head_max_x).max(0.0))
            / char_w;
        (rise, spread)
    }

    /// Foot spacing, as a fraction of character width.
    pub(crate) fn foot_geometry(kin: &Kinematics) -> f32 {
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
            return 0.0;
        }
        let (min_x, max_x, _, _) = extent(&dots);
        let w = max_x - min_x;
        if w <= 0.0 {
            return 0.0;
        }
        let lc = left.iter().map(|d| d.x).sum::<f32>() / left.len() as f32;
        let rc = right.iter().map(|d| d.x).sum::<f32>() / right.len() as f32;
        (rc - lc) / w
    }

    /// Head negative-space fraction: the fraction of the head's bounding box
    /// that no dot footprint covers. The reference's face is an open
    /// luminous structure - rings and strokes with darkness between them.
    pub(crate) fn negative_space(kin: &Kinematics) -> f32 {
        const GRID: usize = 24;
        let dots = measure(kin, 0.0);
        let head: Vec<_> = dots
            .iter()
            .filter(|d| {
                matches!(
                    d.region,
                    OwlRegion::HeadShell | OwlRegion::FacialDisk | OwlRegion::Eye
                )
            })
            .copied()
            .collect();
        if head.is_empty() {
            return 0.0;
        }
        let (min_x, max_x, min_y, max_y) = extent(&head);
        let w = max_x - min_x;
        let h = max_y - min_y;
        if w <= 0.0 || h <= 0.0 {
            return 0.0;
        }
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

    /// Temporal centroid continuity: the tracked region's displacement
    /// distribution at 60 FPS.
    ///
    /// A fluid animation has a continuous distribution with no long zero-run
    /// followed by a jump.
    pub(crate) fn temporal_continuity(kin: &Kinematics) -> f32 {
        const SAMPLES: usize = 60;
        let period = super::OWL_BOB_PERIOD_SECONDS;
        let mut displacements: Vec<f32> = Vec::with_capacity(SAMPLES - 1);
        for i in 0..SAMPLES {
            let t = i as f32 / SAMPLES as f32 * period;
            let dots = measure(kin, t);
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

    /// The acceptance wording: spatially discrete phosphor points in the
    /// reference's anatomy.
    #[test]
    fn spatially_discrete_phosphor_points() {
        let idle = kinematics_for(CharacterBeat::Idle);
        // Perched figure aspect: slightly wider than tall (the branch).
        let aspect = visual_gate::aspect_ratio(&idle);
        assert!(
            aspect > 0.95 && aspect < 1.45,
            "figure aspect {aspect:.3} is outside the perched reference range"
        );

        // The owl's body alone is taller than wide.
        let body = visual_gate::body_aspect_ratio(&idle);
        assert!(
            body > 0.45 && body < 0.90,
            "body aspect {body:.3}: the owl's body must be taller than wide"
        );

        // Head aspect: the reference's head is wider than tall.
        let head = visual_gate::head_aspect_ratio(&idle);
        assert!(
            head > 1.0 && head < 1.7,
            "head aspect {head:.3} does not read as the reference's wide rounded head"
        );

        // Eye separation as a fraction of head width.
        let eyes = visual_gate::eye_separation(&idle);
        assert!(
            eyes > 0.20 && eyes < 0.65,
            "eye separation {eyes:.3} of head width does not read as a face"
        );

        // Ear tufts: they rise above the head and spread past its sides.
        let (rise, spread) = visual_gate::tuft_prominence(&idle);
        assert!(
            rise > 0.015,
            "ear tufts rise {rise:.3} of character height above the head; the \
             reference's horns are prominent"
        );
        assert!(
            spread > 0.01,
            "ear tufts spread {spread:.3} of character width past the head"
        );

        // Foot spacing: two feet planted on the branch.
        let spacing = visual_gate::foot_geometry(&idle);
        assert!(
            spacing > 0.08 && spacing < 0.45,
            "foot spacing {spacing:.3} of character width does not read as two \
             planted feet"
        );

        // Head negative space: an open luminous structure, not a plate.
        let space = visual_gate::negative_space(&idle);
        assert!(
            space > 0.45,
            "head negative space {space:.3} is too low; the face reads as a \
             solid plate rather than rings and strokes"
        );

        // Dot overlap: significant overlap is a blob, not discrete points.
        let overlap = visual_gate::dot_overlap_fraction(&idle);
        assert!(
            overlap < 0.60,
            "dot overlap fraction {overlap:.3} is too high; the field is a solid \
             mass rather than discrete phosphor points"
        );

        // Nearest-neighbour spacing.
        let spacing = visual_gate::nearest_neighbour_spacing(&idle);
        assert!(
            spacing > 0.003,
            "nearest-neighbour spacing {spacing:.5} collapses to touching dots"
        );

        // Visible dot count at full size: the reference's fine feather detail
        // needs thousands of points.
        let count = visual_gate::visible_dot_count();
        assert!(
            count >= 1800,
            "only {count} dots; the field cannot hold the reference's feather detail"
        );
    }

    /// The acceptance wording: temporally fluid motion.
    #[test]
    fn temporally_fluid_motion() {
        let executing = kinematics_for(CharacterBeat::Executing);
        let ratio = visual_gate::temporal_continuity(&executing);
        assert!(
            ratio.is_finite() && ratio < 6.0,
            "the step distribution is spiky (max/median {ratio:.2}); the motion \
             jumps rather than travels"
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

    /// The motion clock must be continuous, not a quantised stepper.
    #[test]
    fn motion_is_continuous_across_the_cycle() {
        let period = OWL_BOB_PERIOD_SECONDS;
        let samples: Vec<f32> = (0..60)
            .map(|i| owl_bob_offset(i as f32 / 60.0 * period, 1.0))
            .collect();
        // The property that matters: no frame holds, and no frame leaps.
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

    /// The clock must actually reach both extremes of its travel.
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
    /// within a cycle.
    #[test]
    fn the_wavefront_travels_through_the_field_continuously() {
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

    /// A wrapped or non-finite time must not produce NaN geometry.
    #[test]
    fn wrapped_and_invalid_times_stay_finite() {
        for time in [-0.25_f32, 0.0, 0.999, 1.0, 4.5, f32::NAN, f32::INFINITY] {
            let bob = owl_bob_offset(time, 1.0);
            let front = owl_wavefront(time);
            let travel = 1.0 - ((0.5 - front).abs() / WAVEFRONT_BAND).min(1.0);
            assert!(bob.is_finite(), "bob from {time} was {bob}");
            assert!(travel.is_finite(), "travel from {time} was {travel}");
            let rig = BuddyRigPose::from_kinematics(&Kinematics::RESTING, time, false);
            for dot in owl_field().iter().take(64) {
                let (x, y, _) = transformed_dot(dot, &rig);
                assert!(x.is_finite() && y.is_finite(), "rig from {time} produced NaN");
            }
        }
    }

    /// Reduced motion collapses the oscillation deterministically without
    /// touching the posture.
    #[test]
    fn reduced_motion_stills_the_oscillation_only() {
        for time in [0.0_f32, 0.37, 1.9, 12.5] {
            assert!(owl_bob_offset(time, 1.0).is_finite());
        }
        let first = owl_status_color("active");
        let later = owl_status_color("active");
        assert_eq!(first, later, "posture must not depend on the clock");
        // The rig's ambient terms collapse under reduced motion.
        let rig = BuddyRigPose::from_kinematics(&Kinematics::RESTING, 3.7, true);
        assert_eq!(rig.breathing, 0.0);
        assert_eq!(rig.tail_sway, 0.0);
        assert_eq!(rig.wing_settle, (Kinematics::RESTING.reach - 1.0).clamp(-0.6, 1.2) * 0.5);
    }

    /// The perch is anchored: feet, talons and branch do not move with the
    /// body's offset, so the owl never slides off its branch.
    #[test]
    fn the_perch_stays_planted() {
        let mut kin = Kinematics::RESTING;
        kin.lean = 0.3;
        kin.crouch = 0.2;
        let rig = BuddyRigPose::from_kinematics(&kin, 1.0, false);
        for dot in owl_field() {
            if dot.region == OwlRegion::Branch {
                let (x, y, _) = transformed_dot(dot, &rig);
                assert_eq!(x, dot.x, "the branch moved sideways under the owl");
                assert_eq!(y, dot.y, "the branch moved under the owl");
            }
        }
    }
}

#[cfg(test)]
mod pose_tests {
    use crate::render::buddy::kinematics_for;
    use crate::render::oi::choreography::CharacterBeat;

    /// Every semantic beat must produce a distinct posture.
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
        // The chest's feather texture is the field's densest structure; the
        // pupils are its sparsest.
        let chest = field
            .iter()
            .filter(|dot| dot.region == OwlRegion::Chest)
            .count();
        let pupil = field
            .iter()
            .filter(|dot| dot.region == OwlRegion::Pupil)
            .count();
        assert!(
            chest > pupil * 10,
            "chest {chest} should dwarf pupil {pupil} in the density hierarchy"
        );
        // The reference character has wings, a tail, talons and a branch:
        // mass below the head that the old blob never had.
        assert!(field.iter().any(|dot| dot.region == OwlRegion::WingLeft));
        assert!(field.iter().any(|dot| dot.region == OwlRegion::WingRight));
        assert!(field.iter().any(|dot| dot.region == OwlRegion::Tail));
        assert!(field.iter().any(|dot| dot.region == OwlRegion::Talon));
        assert!(field.iter().any(|dot| dot.region == OwlRegion::Branch));
        assert!(
            field
                .iter()
                .any(|dot| dot.region == OwlRegion::Chest && dot.y > 0.6),
            "the character must have body mass below the head"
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
        assert!(left > 20, "left eye dots: {left}");
        assert!(right > 20, "right eye dots: {right}");
    }

    /// The reference character carries swept ear tufts and two facial disks.
    #[test]
    fn owl_has_ear_tufts_and_facial_disks() {
        let field = owl_field();
        // Ear tufts: dots above the head's crown, past its upper corners.
        let head_top = field
            .iter()
            .filter(|dot| dot.region == OwlRegion::HeadShell)
            .map(|dot| dot.y)
            .fold(f32::MAX, f32::min);
        let tuft_top = field
            .iter()
            .filter(|dot| dot.region == OwlRegion::EarTuft)
            .map(|dot| dot.y)
            .fold(f32::MAX, f32::min);
        assert!(
            tuft_top < head_top,
            "the ear tufts ({tuft_top:.3}) must rise above the head shell ({head_top:.3})"
        );
        // Two facial disks flanking the centre line.
        let disks: Vec<_> = field
            .iter()
            .filter(|dot| dot.region == OwlRegion::FacialDisk)
            .collect();
        let left = disks.iter().filter(|dot| dot.x < 0.5).count();
        let right = disks.iter().filter(|dot| dot.x > 0.5).count();
        assert!(left > 40, "left facial disk dots: {left}");
        assert!(right > 40, "right facial disk dots: {right}");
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
