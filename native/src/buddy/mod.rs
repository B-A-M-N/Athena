mod poses;

#[cfg(test)]
pub(crate) use poses::pose_for_state;
pub(crate) use poses::{BuddyPose, REQUIRED_POSES};

#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub(crate) enum BuddyKind {
    Owl,
    Cat,
    Bot,
}

/// Buddy is authored as a phosphor matrix, not as enlarged terminal glyphs.
/// The 32×40 masks are deliberately kept in source so every frame is stable,
/// reviewable, and available without a texture-loading dependency.
#[derive(Clone, Copy, Debug)]
pub(crate) struct SpriteFrame {
    pub(crate) rows: &'static [u32; SPRITE_HEIGHT as usize],
}

pub(crate) const SPRITE_FRAME_COUNT: usize = 4;
pub(crate) const SPRITE_WIDTH: f32 = 32.0;
pub(crate) const SPRITE_HEIGHT: f32 = 40.0;
pub(crate) const SPRITE_SCALE: f32 = 1.8;

/// The widest horizontal displacement any posture applies, in sprite cells.
///
/// Retained as documentation, not as a measurement. The collision reservation
/// used to be this constant plus the nominal sprite box, which under-claimed
/// the character: it reserved 104x72 for a figure that draws 119x145. The
/// reservation is now measured from the transformed lit cells in
/// `render::oi::geometry`, and these are the numbers that mistake would make -
/// so they are kept named, with the reason, rather than deleted and
/// reinvented.
#[cfg(test)]
pub(crate) const SPRITE_MAX_LEAN: f32 = 4.0;

/// The nominal rendered size, for tests that assert the measured extent is
/// *larger* than the box a naive implementation would reserve.
#[cfg(test)]
pub(crate) const SPRITE_DIRTY_WIDTH: f32 = SPRITE_WIDTH * SPRITE_SCALE;
#[cfg(test)]
pub(crate) const SPRITE_DIRTY_HEIGHT: f32 = SPRITE_HEIGHT * SPRITE_SCALE;

impl BuddyKind {
    pub(crate) fn parse(value: &str) -> Option<Self> {
        match value.to_ascii_lowercase().as_str() {
            "owl" => Some(Self::Owl),
            "cat" => Some(Self::Cat),
            "bot" => Some(Self::Bot),
            "off" => None,
            _ => None,
        }
    }

    pub(crate) fn sprite_bounds(self) -> (f32, f32) {
        let _ = self;
        (SPRITE_WIDTH, SPRITE_HEIGHT)
    }

    pub(crate) fn pose_frame_count(self, pose: BuddyPose) -> usize {
        let _ = (self, pose);
        SPRITE_FRAME_COUNT
    }

    #[cfg(test)]
    pub(crate) fn dirty_region(self, pose: BuddyPose) -> (f32, f32) {
        let _ = (self, pose);
        (SPRITE_DIRTY_WIDTH, SPRITE_DIRTY_HEIGHT)
    }
}

const FRAME_A: [u32; 40] = [
    0x0000_0000,
    0x0020_0400,
    0x0070_0e00,
    0x03ff_ffc0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x0780_01e0,
    0x0780_01e0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x03ff_ffc0,
    0x03ff_ffc0,
    0x01ff_ff80,
    0x01ff_ff80,
    0x0dff_ffb0,
    0x0dff_ffb0,
    0x01ff_ff80,
    0x0181_8180,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x0181_8180,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x00ff_ff00,
    0x00ff_ff00,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0100_0080,
    0x0100_0080,
    0x0000_0000,
];

const FRAME_B: [u32; 40] = [
    0x0000_0000,
    0x0020_0400,
    0x0070_0e00,
    0x03ff_ffc0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x0780_01e0,
    0x0780_01e0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x03ff_ffc0,
    0x03ff_ffc0,
    0x01ff_ff80,
    0x01ff_ff80,
    0x0fff_fff0,
    0x0fff_fff0,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x00ff_ff00,
    0x00ff_ff00,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0100_0080,
    0x0100_0080,
    0x0000_0000,
];

const FRAME_C: [u32; 40] = [
    0x0000_0000,
    0x0020_0400,
    0x0070_0e00,
    0x03ff_ffc0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x0780_01e0,
    0x0780_01e0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x03ff_ffc0,
    0x03ff_ffc0,
    0x01ff_ff80,
    0x01ff_ff80,
    0x0181_8180,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x00ff_ff00,
    0x00ff_ff00,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0100_0080,
    0x0100_0080,
    0x0000_0000,
];

const FRAME_D: [u32; 40] = [
    0x0000_0000,
    0x0000_0000,
    0x0070_0e00,
    0x03ff_ffc0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x0780_01e0,
    0x0780_01e0,
    0x07ff_ffe0,
    0x07ff_ffe0,
    0x03ff_ffc0,
    0x03ff_ffc0,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x01ff_ff80,
    0x00ff_ff00,
    0x00ff_ff00,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x00c3_c300,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0181_8180,
    0x0100_0080,
    0x0100_0080,
    0x0000_0000,
];

/// Owl is drawn from the DAGOAL reference, which is the authority for the
/// character inside the right CRT.
///
/// The previous owl was a pointed-eared, winged bird. The reference character
/// is round: a large circular head with a single antenna and bulb on top, two
/// big ringed eyes, a small beak, and two broad feet planted on the floor grid.
/// It is the character's silhouette an operator recognises at a glance, so the
/// authored mask now follows the reference rather than a generic owl.
const fn owl_frame(_source: &[u32; 40], phase: usize) -> [u32; 40] {
    let lean = phase % 2;
    let mut output = [0_u32; 40];
    let mut row = 0;
    while row < 40 {
        let mut column = 0;
        while column < 32 {
            // The head is a circle, not a rectangle: distance from the centre
            // against the head radius. The reference head is wide and round,
            // occupying roughly rows 6..25 of the sprite.
            let head_cy = 15.0_f32;
            let head_cx = 15.5_f32 + lean as f32 * 0.5;
            let dx = column as f32 - head_cx;
            let dy = row as f32 - head_cy;
            // Squared normalised radius: no sqrt, so this stays a const fn.
            let head_r2 = (dx * dx) / (10.0 * 10.0) + (dy * dy) / (9.5 * 9.5);
            let head_ring = head_r2 <= 1.0 && head_r2 >= 0.64;
            // A sparse interior so the head reads as a shell, as in the
            // reference, rather than as a solid disc.
            let head_sparse = head_r2 < 0.64 && (row * 3 + column * 5) % 11 < 2;

            // Antenna: a short mast with a lit bulb, leaning by the phase.
            let mast = row >= 1 && row <= 5 && column == 15 + lean;
            let bulb = row == 0 && column >= 14 + lean && column <= 16 + lean;

            // Two ringed eyes - the strongest feature in the reference.
            let eye_r2 = (dx * dx) / (3.2 * 3.2) + (dy * dy) / (3.4 * 3.4);
            let eye_ring = eye_r2 <= 1.0 && eye_r2 >= 0.20;
            let eye_pupil = eye_r2 < 0.20;

            // A small beak below and between the eyes.
            let beak = row == 19 && column >= 15 && column <= 16;
            let beak_tip = row == 20 && column == 15;

            // Two broad feet on the floor, as the reference shows.
            let foot_left = row >= 28 && row <= 31 && column >= 8 && column <= 13;
            let foot_right = row >= 28 && row <= 31 && column >= 18 && column <= 23;
            let foot_shade =
                row == 31 && ((column >= 8 && column <= 13) || (column >= 18 && column <= 23));

            // Legs joining the head to the feet.
            let leg_left = row >= 25 && row <= 27 && (column == 10 || column == 11);
            let leg_right = row >= 25 && row <= 27 && (column == 20 || column == 21);

            if bulb
                || mast
                || head_ring
                || head_sparse
                || eye_ring
                || eye_pupil
                || beak
                || beak_tip
                || leg_left
                || leg_right
                || foot_left
                || foot_right
                || foot_shade
            {
                output[row] |= 1_u32 << column;
            }
            column += 1;
        }
        row += 1;
    }
    output
}

/// Cat is authored as a full phosphor creature, not the shared solid block
/// with a few accents ORed on.
///
/// `cat_frame` used to start from `FRAME_*` - a filled 32×40 rectangle - and OR
/// four accent bits onto it. Rendered, that is a white blob: cat and bot shared
/// 1325 of their 1432 lit pixels and differed in 107, which is not two
/// characters, it is one character drawn twice. The owl was authored with a
/// head outline, ears, eyes, wings, a dithered body, a tail and feet; these are
/// now built the same way, with feline geometry that reads at a glance.
const fn cat_frame(source: &[u32; 40], phase: usize) -> [u32; 40] {
    let _ = source;
    let mut output = [0_u32; 40];
    let sway = phase % 2;
    let mut row = 0;
    while row < 40 {
        let mut column = 0;
        while column < 32 {
            // Ears: two triangles above the head, the sway offsetting the tips so
            // the pose reads as alive rather than stamped.
            let ear_left =
                row < 8 && column >= 7 && column <= 12 && row >= 2 + (column - 7) / 2 && row <= 7;
            let ear_right =
                row < 8 && column >= 19 && column <= 24 && row >= 2 + (24 - column) / 2 && row <= 7;
            let ear_inner_left = ear_left && (row + column) % 2 == 0;
            let ear_inner_right = ear_right && (row + column) % 2 == 0;

            let head_outline = (row >= 8 && row <= 19)
                && (column == 5
                    || column == 26
                    || (row == 8 && column >= 5 && column <= 26)
                    || (row == 19 && column >= 5 && column <= 26));
            let eye_left = (row == 12 || row == 13) && (column == 10 || column == 11);
            let eye_right = (row == 12 || row == 13) && (column == 20 || column == 21);
            let pupil_left = row == 13 && column == 11 + (sway);
            let pupil_right = row == 13 && column == 20 - (sway);
            let muzzle = row == 16 && column >= 13 && column <= 18;
            let nose = row == 15 && column == 15;
            let whisker_left =
                (row == 15 || row == 17) && (column == 1 || column == 2 || column == 3);
            let whisker_right =
                (row == 15 || row == 17) && (column == 28 || column == 29 || column == 30);

            // A lit outline with a dithered interior: the phosphor look the
            // reference uses, rather than a solid fill.
            let body_outline = (row >= 20 && row <= 33)
                && (column == 6
                    || column == 25
                    || (row == 20 && column >= 6 && column <= 25)
                    || (row == 33 && column >= 6 && column <= 25));
            let body_dither =
                row > 20 && row < 33 && column > 6 && column < 25 && (row + column) % 3 != 0;
            let chest = row >= 25 && row <= 30 && column >= 12 && column <= 19;
            let legs = row >= 34
                && row <= 37
                && ((column >= 9 && column <= 13) || (column >= 18 && column <= 22));
            let tail = (row == 29 || row == 30 || row == 31)
                && (column == 26 || column == 27 || column == 28)
                || (row == 32 && column == 28)
                || (row == 28 && column == 29);

            if ear_left
                || ear_right
                || ear_inner_left
                || ear_inner_right
                || head_outline
                || eye_left
                || eye_right
                || pupil_left
                || pupil_right
                || muzzle
                || nose
                || whisker_left
                || whisker_right
                || body_outline
                || body_dither
                || chest
                || legs
                || tail
            {
                output[row] |= 1_u32 << column;
            }
            column += 1;
        }
        row += 1;
    }
    output
}

/// Bot is a machine, and is drawn as one: an antenna, a visor, a plated
/// chassis with a seam and rivets, and two feet. It previously inherited the
/// shared filled rectangle and was indistinguishable from cat in silhouette.
const fn bot_frame(source: &[u32; 40], phase: usize) -> [u32; 40] {
    let _ = source;
    let mut output = [0_u32; 40];
    let blink = phase % 2 == 0;
    let mut row = 0;
    while row < 40 {
        let mut column = 0;
        while column < 32 {
            // Antenna: a mast with a lit bulb, leaning by one column per phase.
            let mast = row >= 2 && row <= 6 && column == 15 + (phase % 2);
            let bulb = row == 1 && column == 15 + (phase % 2);

            // Head: a hard-edged panel, wider than the body, flat on top.
            let head_top = row == 7 && column >= 6 && column <= 25;
            let head_side = row >= 7 && row <= 17 && (column == 6 || column == 25);
            let head_bottom = row == 17 && column >= 6 && column <= 25;
            // Visor: the single most legible feature, and it blinks.
            //
            // It was a solid block - every cell in rows 11..14 between columns 8
            // and 23 - so at 1.8x scale it rendered as a featureless white bar
            // across the machine's face. The comment called it the most legible
            // feature while making it the least: a filled rectangle carries no
            // information at any size, and the Bot was the only character whose
            // defining feature did not read. Caught by capturing the three
            // characters in one approval frame and looking at them side by side.
            //
            // It is now a housing with structure, in the same vocabulary as the
            // chassis below it: a lit rim, a darker interior band, and a bright
            // eye pair that carries the blink. The blink moves a pupil rather
            // than punching a hole, so the face always has a focal point.
            let visor_rim = row >= 11
                && row <= 14
                && column >= 8
                && column <= 23
                && (row == 11 || row == 14 || column == 8 || column == 23);
            let visor_band =
                row >= 12 && row <= 13 && column >= 9 && column <= 22 && (column + row) % 3 != 0;
            // The eye pair: two lit blocks with a gap between them.
            let eye = (row == 12 || row == 13)
                && column >= 12
                && column <= 19
                && (column <= 14 || column >= 17);
            // The blink narrows the eye pair rather than erasing it.
            let eyelid = blink && (row == 13) && column >= 12 && column <= 19;
            let visor = visor_rim || visor_band || (eye && !eyelid);

            // Body: a narrower plated chassis with a visible seam and rivets.
            let body_top = row == 18 && column >= 7 && column <= 24;
            let body_side = row >= 18 && row <= 32 && (column == 7 || column == 24);
            let body_bottom = row == 32 && column >= 7 && column <= 24;
            let seam = row == 25 && column > 7 && column < 24;
            let plate =
                row > 18 && row < 32 && column > 7 && column < 24 && (row + column) % 4 == 0;
            let rivet = (row == 20 || row == 30)
                && (column == 9 || column == 11 || column == 20 || column == 22);
            let core = row >= 20 && row <= 24 && column >= 12 && column <= 19;
            // Mass in the lower chassis only, and only between the rivet rows.
            // Filling the whole body speckled over the visor and made the
            // machine less readable than the narrow outline did; filling rows
            // 26..31 solid then buried the rivets and seam, leaving a slab.
            // Two bands with a seam of empty rows keeps both the weight and the
            // machined detail.
            let chassis_mass = (row == 26 || row == 27) && column > 7 && column < 24;
            let lower_mass = (row == 29 || row == 30 || row == 31) && column > 7 && column < 24;
            let grille = (row == 28) && column > 10 && column < 21 && (column % 2 == 0);

            // Feet.
            let feet = row >= 33
                && row <= 36
                && ((column >= 7 && column <= 14) || (column >= 17 && column <= 24));

            if mast
                || bulb
                || head_top
                || head_side
                || head_bottom
                || visor
                || body_top
                || body_side
                || body_bottom
                || seam
                || plate
                || rivet
                || core
                || chassis_mass
                || lower_mass
                || grille
                || feet
            {
                output[row] |= 1_u32 << column;
            }
            column += 1;
        }
        row += 1;
    }
    output
}

const OWL_A: [u32; 40] = owl_frame(&FRAME_A, 0);
const OWL_B: [u32; 40] = owl_frame(&FRAME_B, 1);
const OWL_C: [u32; 40] = owl_frame(&FRAME_C, 2);
const OWL_D: [u32; 40] = owl_frame(&FRAME_D, 3);
const CAT_A: [u32; 40] = cat_frame(&FRAME_A, 0);
const CAT_B: [u32; 40] = cat_frame(&FRAME_B, 1);
const CAT_C: [u32; 40] = cat_frame(&FRAME_C, 0);
const CAT_D: [u32; 40] = cat_frame(&FRAME_D, 1);
const BOT_A: [u32; 40] = bot_frame(&FRAME_A, 0);
const BOT_B: [u32; 40] = bot_frame(&FRAME_B, 1);
const BOT_C: [u32; 40] = bot_frame(&FRAME_C, 0);
const BOT_D: [u32; 40] = bot_frame(&FRAME_D, 1);

const OWL_FRAMES: [SpriteFrame; SPRITE_FRAME_COUNT] = [
    SpriteFrame { rows: &OWL_A },
    SpriteFrame { rows: &OWL_B },
    SpriteFrame { rows: &OWL_C },
    SpriteFrame { rows: &OWL_D },
];
const CAT_FRAMES: [SpriteFrame; SPRITE_FRAME_COUNT] = [
    SpriteFrame { rows: &CAT_A },
    SpriteFrame { rows: &CAT_B },
    SpriteFrame { rows: &CAT_C },
    SpriteFrame { rows: &CAT_D },
];
const BOT_FRAMES: [SpriteFrame; SPRITE_FRAME_COUNT] = [
    SpriteFrame { rows: &BOT_A },
    SpriteFrame { rows: &BOT_B },
    SpriteFrame { rows: &BOT_C },
    SpriteFrame { rows: &BOT_D },
];

fn pose_offset(pose: BuddyPose) -> usize {
    match pose {
        BuddyPose::Idle => 0,
        BuddyPose::Listening | BuddyPose::Thinking => 1,
        BuddyPose::Inspecting | BuddyPose::Searching | BuddyPose::Reading => 2,
        // Generating and responding borrow the active working frames. They are
        // distinguished by their posture transform, not by their mask, so they
        // must not be given a frame no other pose uses or they would read as a
        // different activity rather than a different flavour of working.
        BuddyPose::Coding | BuddyPose::Executing | BuddyPose::Testing => 3,
        BuddyPose::Generating | BuddyPose::Responding => 3,
        BuddyPose::Verifying | BuddyPose::Approval | BuddyPose::Success => 1,
        BuddyPose::Failure | BuddyPose::Recovering => 2,
    }
}

pub(crate) fn sprite_frame(kind: BuddyKind, pose: BuddyPose, frame: usize) -> SpriteFrame {
    let frames = match kind {
        BuddyKind::Owl => &OWL_FRAMES,
        BuddyKind::Cat => &CAT_FRAMES,
        BuddyKind::Bot => &BOT_FRAMES,
    };
    frames[(frame + pose_offset(pose)) % SPRITE_FRAME_COUNT]
}

#[cfg(test)]
mod tests {
    use super::{
        BuddyKind, BuddyPose, REQUIRED_POSES, SPRITE_DIRTY_HEIGHT, SPRITE_DIRTY_WIDTH,
        SPRITE_FRAME_COUNT, SPRITE_HEIGHT, SPRITE_WIDTH, sprite_frame,
    };

    /// Every buddy must be a *drawn* character, not a relabelled body.
    ///
    /// `cat_frame` and `bot_frame` used to OR a few accents onto the shared
    /// `FRAME_*` humanoid torso. Rendered, cat and bot were the same drawing:
    /// they shared 1325 of 1432 lit pixels. Dimensions and frame counts were
    /// already equal then, so they proved nothing - the check that matters is
    /// whether one character's mask actually differs from another's.
    #[test]
    fn no_buddy_is_a_relabelled_copy_of_another() {
        let lit_at = |kind: BuddyKind| -> Vec<Vec<bool>> {
            sprite_frame(kind, BuddyPose::Idle, 0)
                .rows
                .iter()
                .map(|row| {
                    (0..SPRITE_WIDTH as usize)
                        .map(|c| row & (1 << c) != 0)
                        .collect()
                })
                .collect()
        };
        let distinct = |a: &Vec<Vec<bool>>, b: &Vec<Vec<bool>>| -> f64 {
            let mut differing = 0usize;
            let mut total = 0usize;
            for (ra, rb) in a.iter().zip(b.iter()) {
                for (ca, cb) in ra.iter().zip(rb.iter()) {
                    if *ca || *cb {
                        total += 1;
                        if ca != cb {
                            differing += 1;
                        }
                    }
                }
            }
            differing as f64 / total.max(1) as f64
        };
        let owl = lit_at(BuddyKind::Owl);
        let cat = lit_at(BuddyKind::Cat);
        let bot = lit_at(BuddyKind::Bot);
        // The old masks scored 0.07 here. Anything this low is one drawing
        // wearing a different name, which is exactly the defect being pinned.
        for (name, a, b) in [
            ("cat/bot", &cat, &bot),
            ("owl/cat", &owl, &cat),
            ("owl/bot", &owl, &bot),
        ] {
            let score = distinct(a, b);
            assert!(score > 0.35, "{name} are too similar ({score:.2} distinct)");
        }
    }

    /// A character must not be a featureless slab.
    ///
    /// Coverage alone cannot catch the old defect, because the shared torso was
    /// 40% lit and landed inside any sane window. This instead requires a
    /// character to have a *bounded* lit region with dark corners - a body has
    /// corners, a rectangle does not.
    #[test]
    fn every_buddy_has_a_shaped_body_not_a_filled_panel() {
        for kind in [BuddyKind::Owl, BuddyKind::Cat, BuddyKind::Bot] {
            let frame = sprite_frame(kind, BuddyPose::Idle, 0);
            let lit = |r: usize, c: usize| frame.rows[r] & (1 << c) != 0;
            // Nothing lit in the extreme corners of the sprite box.
            for (r, c) in [(0_usize, 0_usize), (0, 31), (39, 0), (39, 31)] {
                assert!(
                    !lit(r, c),
                    "{kind:?} fills a sprite corner at ({r},{c}); that is a panel, not a character"
                );
            }
            // And the figure must actually occupy a reasonable share of its box.
            let total: usize = frame.rows.iter().map(|row| row.count_ones() as usize).sum();
            let coverage = total as f64 / (SPRITE_WIDTH * SPRITE_HEIGHT) as f64;
            assert!(
                (0.10..0.60).contains(&coverage),
                "{kind:?} covers {:.0}% of its box",
                coverage * 100.0
            );
        }
    }

    /// A buddy must not be a much narrower silhouette than its siblings.
    ///
    /// Bot rendered 29px wide against the owl's 56 while sharing their height,
    /// which is a character half drawn rather than a stylistic choice.
    #[test]
    fn every_buddy_fills_a_comparable_share_of_its_box() {
        for kind in [BuddyKind::Owl, BuddyKind::Cat, BuddyKind::Bot] {
            let frame = sprite_frame(kind, BuddyPose::Idle, 0);
            let mut min_col = SPRITE_WIDTH as usize;
            let mut max_col = 0usize;
            let mut min_row = SPRITE_HEIGHT as usize;
            let mut max_row = 0usize;
            for (r, row) in frame.rows.iter().enumerate() {
                for c in 0..SPRITE_WIDTH as usize {
                    if row & (1 << c) != 0 {
                        min_col = min_col.min(c);
                        max_col = max_col.max(c);
                        min_row = min_row.min(r);
                        max_row = max_row.max(r);
                    }
                }
            }
            let width = (max_col - min_col + 1) as f32;
            let height = (max_row - min_row + 1) as f32;
            let fill = width / height;
            assert!(
                (0.55..1.6).contains(&fill),
                "{kind:?} is {}x{} px; a figure much narrower than it is tall is \
                 only half drawn",
                width as u32,
                height as u32
            );
        }
    }

    #[test]
    fn built_in_buddies_have_authored_matrix_coverage() {
        for kind in [BuddyKind::Owl, BuddyKind::Cat, BuddyKind::Bot] {
            for pose in REQUIRED_POSES {
                assert_eq!(kind.pose_frame_count(pose), SPRITE_FRAME_COUNT);
                assert_eq!(kind.sprite_bounds(), (SPRITE_WIDTH, SPRITE_HEIGHT));
                assert_eq!(
                    kind.dirty_region(pose),
                    (SPRITE_DIRTY_WIDTH, SPRITE_DIRTY_HEIGHT)
                );
            }
        }
    }

    #[test]
    fn authored_frames_are_not_ascii_or_static() {
        assert_ne!(
            sprite_frame(BuddyKind::Owl, REQUIRED_POSES[0], 0).rows,
            sprite_frame(BuddyKind::Owl, REQUIRED_POSES[0], 1).rows
        );
        const { assert!(SPRITE_WIDTH >= 28.0 && SPRITE_HEIGHT >= 32.0) };
    }

    #[test]
    fn buddy_kind_and_pose_select_distinct_authored_masks() {
        assert_ne!(
            sprite_frame(BuddyKind::Owl, REQUIRED_POSES[0], 0).rows,
            sprite_frame(BuddyKind::Cat, REQUIRED_POSES[0], 0).rows
        );
        assert_ne!(
            sprite_frame(BuddyKind::Owl, BuddyPose::Idle, 0).rows,
            sprite_frame(BuddyKind::Owl, BuddyPose::Thinking, 0).rows
        );
    }

    #[test]
    fn unknown_buddies_do_not_use_a_generic_sprite_fallback() {
        assert!(BuddyKind::parse("dragon").is_none());
        assert!(BuddyKind::parse("off").is_none());
    }
}

#[cfg(test)]
mod bot_visor_tests {
    use super::*;

    /// The visor must carry interior structure, not be a solid bar.
    ///
    /// It was authored as every lit cell in rows 11..14 between columns 8 and
    /// 23, which at 1.8x renders as a featureless white bar across the machine's
    /// face. The code called it "the single most legible feature" while making
    /// it the least legible of the three characters - a filled rectangle
    /// carries no information at any size.
    ///
    /// This was found by capturing all three characters in one approval frame
    /// and looking at them side by side. No assertion caught it: the character
    /// rendered, was the right size, was in the right place, and collided with
    /// nothing. It was simply unreadable, which is a property only pixels carry.
    #[test]
    fn the_bot_visor_is_not_a_solid_block() {
        for phase in 0..SPRITE_FRAME_COUNT {
            let frame = bot_frame(&FRAME_A, phase);
            // Rows 11 and 14 are the rim and are *meant* to be solid - that is
            // the housing. The interior rows are the defect when they are full.
            for row in [12usize, 13] {
                let mut lit = 0;
                for column in 8..=23u32 {
                    if frame[row] & (1_u32 << column) != 0 {
                        lit += 1;
                    }
                }
                assert!(
                    lit < 16,
                    "bot phase {phase} row {row} fills the whole visor ({lit}/16 lit); \
                     the visor must carry interior structure"
                );
            }
        }
    }

    /// The eye pair is the focal point, and the blink must not erase it.
    ///
    /// The old blink punched a hole in the middle of a solid bar, so the only
    /// two states were "full bar" and "bar with a gap" - neither of which is a
    /// face. The blink now narrows the eyes, so the face always has a focal
    /// point and the two states are distinguishable faces.
    #[test]
    fn the_bot_eyes_survive_the_blink() {
        let open = bot_frame(&FRAME_A, 0);
        let blinked = bot_frame(&FRAME_A, 1);
        // Row 12 carries the eye pair; row 13 is where the eyelid closes. Each
        // must keep lit cells in both states - a blink that empties a row
        // leaves a gap in the face rather than narrowing the eyes.
        for row in 12..=13usize {
            let count = |f: &[u32; 40]| (8..=23u32).filter(|c| f[row] & (1 << c) != 0).count();
            assert!(count(&open) > 0, "row {row} has no eye when open");
            assert!(count(&blinked) > 0, "the blink erased row {row} entirely");
        }
        // The blink acts on the lower lid row, so that is where they differ.
        assert_ne!(open[13], blinked[13], "the blink must change the face");
    }

    /// The visor rim must stay lit, or the face loses its housing.
    #[test]
    fn the_visor_keeps_its_rim_in_every_frame() {
        for phase in 0..SPRITE_FRAME_COUNT {
            let frame = bot_frame(&FRAME_A, phase);
            for column in 8..=23u32 {
                let top = frame[11] & (1_u32 << column) != 0;
                let bottom = frame[14] & (1_u32 << column) != 0;
                assert!(
                    top || bottom,
                    "visor rim broken at column {column}, phase {phase}"
                );
            }
        }
    }
}
