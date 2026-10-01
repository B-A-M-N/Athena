//! OI render targets.
//!
//! The information layer is the scene: one high-resolution framebuffer the
//! renderer composes into and presents directly. There is no low-resolution
//! fallback to accidentally bind instead.

use super::buddy_choreography::BuddyChoreography;
use super::composition::SceneComposition;
use super::layout::{SceneLayout, scene_safe_area};
use super::{
    BuddyMotion, INFO_DENSITY_RATIO, OVERSCAN, RENDER_HEIGHT, RENDER_WIDTH, SCENE_HEIGHT,
    SCENE_WIDTH, buddy_target, motion_position,
};

/// The safe area's unobscured right edge for this projection.
fn right_of(projection: &Projection) -> f32 {
    scene_safe_area(projection.attention_items.len()).unobscured_right
}
use crate::platform::*;
use crate::{Projection, VisualMode};
use std::cell::RefCell;

/// The OI render target: the scene's high-resolution framebuffer and texture.
///
/// Every OI pass composes into it, and presentation samples it directly —
/// there is no low-resolution fallback to accidentally bind instead.
pub(crate) struct OiTarget {
    pub(super) info_framebuffer: u32,
    /// The glyph atlas built from the window's own FontCatalog, constructed
    /// after the GL context exists. The scene text path reads it through the
    /// painter rather than threading it through 70 positional arguments.
    pub(super) glyph_atlas: Option<crate::render::oi::glyph_atlas::OiGlyphAtlas>,
    pub(super) info_texture: u32,
    pub(super) enabled: bool,
    pub(super) buddy_motion: RefCell<BuddyMotion>,
    /// The character's own presentation state: which pose it is leaving, which
    /// it is arriving at, and how far through it is.
    ///
    /// Kept separate from `buddy_motion` rather than folded into it.
    /// `BuddyMotion` is the collision-motion struct - it answers "where is the
    /// character going and is the route legal" - and a pose transition is an
    /// independent question. Overloading the struct would mean a change to a
    /// collision concern could reset a pose transition, and a pose transition
    /// could invalidate a route that had already been checked.
    pub(super) posture: RefCell<BuddyChoreography>,
}

pub(crate) fn dump_framebuffer(target: &OiTarget, path: &str) -> Result<(), String> {
    if !target.enabled() {
        return Err("OI framebuffer is unavailable on this OpenGL visual".to_owned());
    }
    let width = (SCENE_WIDTH * INFO_DENSITY_RATIO) as usize;
    let height = (SCENE_HEIGHT * INFO_DENSITY_RATIO) as usize;
    // Read the visible window from the centre of the overscanned buffer at the
    // information layer's physical density, so the dump is the canonical
    // high-resolution scene the renderer actually composes into — not the
    // legacy low-resolution target. The margin exists only to feed the barrel.
    let margin = (OVERSCAN * INFO_DENSITY_RATIO) as i32;
    let mut pixels = vec![0_u8; width * height * 4];
    unsafe {
        glBindFramebuffer(GL_FRAMEBUFFER, target.info_framebuffer);
        glReadPixels(
            margin,
            margin,
            width as c_int,
            height as c_int,
            GL_RGBA,
            GL_UNSIGNED_BYTE,
            pixels.as_mut_ptr().cast(),
        );
        glBindFramebuffer(GL_FRAMEBUFFER, 0);
    }
    let file = std::fs::File::create(path).map_err(|error| format!("create OI dump: {error}"))?;
    let writer = std::io::BufWriter::new(file);
    let mut encoder = png::Encoder::new(writer, width as u32, height as u32);
    encoder.set_color(png::ColorType::Rgba);
    encoder.set_depth(png::BitDepth::Eight);
    let mut output = encoder
        .write_header()
        .map_err(|error| format!("write OI PNG header: {error}"))?;
    for row in 0..height / 2 {
        let opposite = height - 1 - row;
        for column in 0..width * 4 {
            pixels.swap(row * width * 4 + column, opposite * width * 4 + column);
        }
    }
    output
        .write_image_data(&pixels)
        .map_err(|error| format!("write OI PNG: {error}"))?;
    Ok(())
}

impl OiTarget {
    /// A disabled target for unit tests that exercise the draw path's
    /// fallback branches without a GL context.
    #[cfg(test)]
    pub(crate) fn disabled_for_test() -> Self {
        Self {
            info_framebuffer: 0,
            info_texture: 0,
            glyph_atlas: None,
            enabled: false,
            buddy_motion: RefCell::new(BuddyMotion::default()),
            posture: RefCell::new(BuddyChoreography::default()),
        }
    }

    pub(crate) fn new() -> Self {
        let mut info_framebuffer = 0;
        let mut info_texture = 0;
        unsafe {
            glGenFramebuffers(1, &mut info_framebuffer);
            glGenTextures(1, &mut info_texture);
            if info_framebuffer == 0 || info_texture == 0 {
                if info_framebuffer != 0 {
                    glDeleteFramebuffers(1, &info_framebuffer);
                }
                if info_texture != 0 {
                    glDeleteTextures(1, &info_texture);
                }
                return Self {
                    info_framebuffer: 0,
                    info_texture: 0,
                    glyph_atlas: None,
                    enabled: false,
                    buddy_motion: RefCell::new(BuddyMotion::default()),
                    posture: RefCell::new(BuddyChoreography::default()),
                };
            }
            glBindTexture(GL_TEXTURE_2D, info_texture);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
            // The information layer *is* the scene: it renders at four times
            // the logical density so phosphor dots, glyphs and panel strokes
            // all land on real pixels. Every OI pass composes into this one
            // framebuffer and presentation samples it directly.
            let info_width = (RENDER_WIDTH * INFO_DENSITY_RATIO) as i32;
            let info_height = (RENDER_HEIGHT * INFO_DENSITY_RATIO) as i32;
            glTexImage2D(
                GL_TEXTURE_2D,
                0,
                GL_RGBA as c_int,
                info_width,
                info_height,
                0,
                GL_RGBA,
                GL_UNSIGNED_BYTE,
                std::ptr::null(),
            );
            glBindFramebuffer(GL_FRAMEBUFFER, info_framebuffer);
            glFramebufferTexture2D(
                GL_FRAMEBUFFER,
                GL_COLOR_ATTACHMENT0,
                GL_TEXTURE_2D,
                info_texture,
                0,
            );
            let info_complete = glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE;
            glBindFramebuffer(GL_FRAMEBUFFER, 0);
            glBindTexture(GL_TEXTURE_2D, 0);
            if !info_complete {
                glDeleteFramebuffers(1, &info_framebuffer);
                glDeleteTextures(1, &info_texture);
                return Self {
                    info_framebuffer: 0,
                    info_texture: 0,
                    glyph_atlas: None,
                    enabled: false,
                    buddy_motion: RefCell::new(BuddyMotion::default()),
                    posture: RefCell::new(BuddyChoreography::default()),
                };
            }
        }
        Self {
            info_framebuffer,
            info_texture,
            glyph_atlas: None,
            enabled: true,
            buddy_motion: RefCell::new(BuddyMotion::default()),
            posture: RefCell::new(BuddyChoreography::default()),
        }
    }

    pub(crate) fn enabled(&self) -> bool {
        self.enabled
    }

    /// Attach the glyph atlas built by the window runtime.
    pub(crate) fn set_glyph_atlas(&mut self, atlas: crate::render::oi::glyph_atlas::OiGlyphAtlas) {
        self.glyph_atlas = Some(atlas);
    }

    /// The attached atlas, when the window built one.
    #[allow(dead_code)]
    pub(crate) fn glyph_atlas(&self) -> Option<&crate::render::oi::glyph_atlas::OiGlyphAtlas> {
        self.glyph_atlas.as_ref()
    }

    /// Where the character is drawn this frame.
    ///
    /// `composition` is the frame's *already resolved* composition, passed in
    /// by the caller. This used to compose the entire scene itself - telemetry,
    /// rail and runtime graph - to get a position, and the caller composed it
    /// again for its own reservations, so the two passes could each reach a
    /// different answer about the same frame. One composition per frame, shared
    /// by positioning, drawing, telemetry and the gates.
    pub(crate) fn buddy_position(
        &self,
        projection: &Projection,
        mode: VisualMode,
        phase: f32,
        animated: bool,
        composition: &SceneComposition,
        layout: &SceneLayout,
    ) -> Option<(f32, f32)> {
        // `NoRoom` means the character is not drawn at all.
        //
        // It used to be turned into a fabricated centre coordinate - and then
        // drawn, because the `legal` flag that recorded the fabrication was
        // discarded by the caller. So `NoRoom` did not mean "Buddy is not
        // drawn", it meant "draw Buddy in the middle of a scene that had room
        // for nothing", which is precisely the case where drawing it is worst.
        // The character's contract is that the content is what survives, and
        // this is where that is enforced.
        composition.placement.centre()?;
        // The measured extent *as drawn this frame*. Clamping to the full-size
        // extent instead would push a compact character back out toward the
        // content it had just been shrunk to avoid.
        let extent = composition.placed_extent();
        let half_width = extent.half_width;
        let half_height = extent.half_height;
        let safe_right = right_of(projection);
        let clamp_x = |x: f32| x.clamp(half_width, (safe_right - half_width).max(half_width));
        let clamp_y = |y: f32| y.clamp(half_height, SCENE_HEIGHT - half_height);
        // The frame's own composition, not a second one. The old call site
        // passed only `right`, so the function composed the frame again inside
        // itself - which is why "one measured composition per frame" was a
        // comment rather than a property.
        //
        // `None` here is the `NoRoom` case already handled above, kept as an
        // `expect` rather than a silent fallback: reaching it would mean the
        // placement check and the target disagreed about the same composition,
        // which is a bug rather than a condition.
        let raw = buddy_target(projection, mode, layout, composition)
            .expect("the placement was already checked for a slot");
        let desired = (clamp_x(raw.0), clamp_y(raw.1));
        let mut motion = self.buddy_motion.borrow_mut();
        if !motion.initialized {
            motion.initialized = true;
            motion.mode = mode;
            motion.from = desired;
            motion.current = desired;
            motion.target = desired;
        } else if motion.mode != mode || motion.target != desired {
            let current = motion_position(&motion, phase);
            // Both ends of the move must be legal, and so must the route. An
            // eased walk that crosses the approval rail is the same collision
            // as landing on it; when the route is blocked the character cuts
            // rather than passing through, because there is no legal way to
            // travel there this frame and the destination is the one the
            // operator is waiting to read.
            // A cut is only warranted when both ends are legal and the route
            // between them is not: that is a genuine pass-through. If the
            // start is already in a reserved region the character is leaving a
            // position it should not have held, and cutting there would turn a
            // reflow into a jump - the very artefact the continuity check
            // exists to catch.
            let start_clear =
                crate::render::oi::motion::buddy_anchor_is_clear(current, composition);
            let route_clear = start_clear
                && crate::render::oi::motion::route_is_clear(current, desired, composition);
            motion.mode = mode;
            motion.from = current;
            motion.current = current;
            motion.target = desired;
            motion.started_at = phase;
            apply_cut(&mut motion, desired, route_clear);
        }
        if !animated || motion.cut {
            motion.current = motion.target;
            motion.cut = false;
        } else {
            motion.current = motion_position(&motion, phase);
        }
        // Keep the anchor fractional: the 4x physical rasterisation is the
        // only quantisation the character's motion needs. Rounding to a whole
        // logical pixel here would make the whole body step four physical
        // pixels at a time even though each dot's own transform is smooth.
        Some((clamp_x(motion.current.0), clamp_y(motion.current.1)))
    }
}

impl Drop for OiTarget {
    fn drop(&mut self) {
        if !self.enabled {
            return;
        }
        unsafe {
            glDeleteFramebuffers(1, &self.info_framebuffer);
            glDeleteTextures(1, &self.info_texture);
        }
    }
}

/// Begin a move, or cut across it when the route is blocked.
///
/// A cut is a reflow, not a jump along a path the character never walked. The
/// subtlety is that landing the character at the destination is not enough: the
/// ease that follows interpolates from `from`, so leaving `from` at the old
/// position makes the character appear at its destination for one frame, slide
/// back along the abandoned route, and arrive again. A live capture showed
/// exactly that - at 35% progress the character was already at its destination,
/// and two frames later it reached the same destination a second time.
///
/// So a cut rewrites `from` as well as `current`. The state then describes where
/// the character is, and the ease has nothing to travel.
///
/// Kept separate from `buddy_position` so the transition is testable without a
/// live framebuffer, which is the only place the defect was ever visible.
fn apply_cut(motion: &mut BuddyMotion, desired: (f32, f32), route_clear: bool) {
    if route_clear {
        return;
    }
    motion.cut = true;
    motion.from = desired;
}

#[cfg(test)]
mod ease_continuity_tests {
    use super::*;
    use crate::render::oi::motion::motion_position;

    /// A clear route must still ease, and must pass through the route.
    ///
    /// The cut fix rewrites `from` when the route is blocked. If it did that
    /// unconditionally it would turn every move into a teleport, and no test of
    /// the cut case would notice - every cut case looks identical whether the
    /// character eased there or jumped. So the clear case is asserted
    /// separately: a real move must produce positions strictly between the two
    /// endpoints, in order, with no repeats.
    #[test]
    fn a_clear_route_eases_through_intermediate_positions() {
        let from = (250.0_f32, 170.0_f32);
        let target = (330.0_f32, 170.0_f32);
        let mut motion = BuddyMotion {
            initialized: true,
            mode: VisualMode::Execute,
            from,
            current: from,
            target,
            started_at: 0.0,
            cut: false,
        };

        // No cut: the route is clear.
        apply_cut(&mut motion, target, true);
        assert!(!motion.cut, "a clear route must not cut");
        assert_eq!(
            motion.from, from,
            "a clear route keeps the character where it is"
        );

        // Walk the ease and collect where the character actually is.
        let mut visited = Vec::new();
        for step in 0..=12 {
            let phase = step as f32 * 0.03;
            let point = motion_position(&motion, phase);
            if visited.last() != Some(&point) {
                visited.push(point);
            }
        }

        assert!(
            visited.len() > 2,
            "a clear route must pass through intermediate positions"
        );
        assert_eq!(
            visited.first(),
            Some(&from),
            "the ease must start where the character is"
        );
        assert_eq!(
            visited.last(),
            Some(&target),
            "the ease must end at the target"
        );
        // Monotonic along x: the character travels, it does not wander back.
        let xs: Vec<f32> = visited.iter().map(|p| p.0).collect();
        assert!(
            xs.windows(2).all(|w| w[1] >= w[0]),
            "the ease must be monotonic in x, got {xs:?}"
        );
    }

    /// The two branches must be distinguishable: a cut has no intermediate
    /// positions and an ease must have some. Without this, a fix that cut
    /// unconditionally would pass every other test here.
    #[test]
    fn a_cut_and_an_ease_are_different_behaviours() {
        let target = (330.0_f32, 170.0_f32);
        let start = (250.0_f32, 170.0_f32);

        let mut eased = BuddyMotion {
            initialized: true,
            mode: VisualMode::Execute,
            from: start,
            current: start,
            target,
            started_at: 0.0,
            cut: false,
        };
        apply_cut(&mut eased, target, true);
        let mut cut = BuddyMotion {
            initialized: true,
            mode: VisualMode::Execute,
            from: start,
            current: start,
            target,
            started_at: 0.0,
            cut: false,
        };
        apply_cut(&mut cut, target, false);
        cut.current = cut.target;

        let count = |m: &BuddyMotion| {
            let mut seen = Vec::new();
            for step in 0..=12 {
                let p = motion_position(m, step as f32 * 0.03);
                if seen.last() != Some(&p) {
                    seen.push(p);
                }
            }
            seen.len()
        };
        assert!(
            count(&eased) > count(&cut),
            "an ease ({}) must pass through more positions than a cut ({})",
            count(&eased),
            count(&cut)
        );
        assert_eq!(count(&cut), 1, "a cut must not travel at all");
    }
}

#[cfg(test)]
mod cut_continuity_tests {
    use super::*;

    /// A cut must leave the motion state describing where the character is.
    ///
    /// The cut landed the character at its destination but left `from` pointing
    /// at the old position, so the ease that followed walked a route the
    /// character was no longer on: it appeared at the destination for one frame,
    /// slid back along the abandoned path, and arrived again. A live capture
    /// showed the character at its destination while the ease was 35% complete,
    /// and reaching the same destination two frames later.
    ///
    /// This drives the real `apply_cut`, so removing the fix from that function
    /// fails here rather than passing a test that only restates the intent.
    #[test]
    fn a_cut_rewrites_from_so_the_ease_has_nowhere_to_go() {
        let desired = (343.0_f32, 128.0_f32);
        let mut motion = BuddyMotion {
            initialized: true,
            mode: VisualMode::Approval,
            from: (328.0, 178.0),
            current: (328.0, 178.0),
            target: desired,
            started_at: 0.0,
            cut: false,
        };

        apply_cut(&mut motion, desired, false);

        assert!(motion.cut, "a blocked route must cut");
        // The character lands here...
        motion.current = motion.target;
        // ...and the ease starts here too, so it has no path to walk.
        assert_eq!(
            motion.from, motion.target,
            "a cut left `from` at the old position, so the ease would walk a \
             route the character is no longer on"
        );
        for t in [0.0_f32, 0.35, 0.5, 1.0] {
            let eased = 1.0 - (1.0 - t).powi(3);
            let point = (
                motion.from.0 + (motion.target.0 - motion.from.0) * eased,
                motion.from.1 + (motion.target.1 - motion.from.1) * eased,
            );
            assert_eq!(point, motion.target, "a cut travelled at progress {t}");
        }
    }

    /// A clear route must not cut, and must leave `from` where the character is.
    #[test]
    fn a_clear_route_eases_normally() {
        let desired = (343.0_f32, 128.0_f32);
        let mut motion = BuddyMotion {
            initialized: true,
            mode: VisualMode::Approval,
            from: (328.0, 178.0),
            current: (328.0, 178.0),
            target: desired,
            started_at: 0.0,
            cut: false,
        };
        apply_cut(&mut motion, desired, true);
        assert!(!motion.cut, "a clear route must not cut");
        assert_eq!(
            motion.from,
            (328.0, 178.0),
            "a clear route must keep the character where it is, so the ease \
             walks a real path"
        );
    }
}
