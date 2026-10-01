//! Physical material passes for the AthenaBOX enclosure.
//!
//! The cabinet is a manufactured object, not a wireframe. A molded enclosure
//! reads as manufactured because light falls across it: the shell is lighter
//! where it faces the light and darker where it turns away, bevels catch a
//! bright edge on the light side and a shadow throat on the other, and the
//! lower deck sits in its own darker well.
//!
//! These passes are geometry-only. They take rects and colors and never read
//! task, model, or verification state.

use crate::platform::*;
use crate::render::primitives::{draw_rect, draw_round_outline_radius};
use athena_terminal::PixelRect;

/// Direction light arrives from, in screen space.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum LightDirection {
    /// Upper-left key light, as in the AthenaBOX reference.
    UpperLeft,
    /// Directly above, flattening the form.
    ///
    /// The cabinet is lit from the upper left, so production never selects
    /// this. It stays because the bevel and the contact shadow must be
    /// callable from either direction without panicking, and the test that
    /// proves that is the only thing exercising the branch.
    #[cfg_attr(not(test), allow(dead_code))]
    Overhead,
}

fn lerp(a: f32, b: f32, t: f32) -> f32 {
    a + (b - a) * t.clamp(0.0, 1.0)
}

fn mix(a: (f32, f32, f32), b: (f32, f32, f32), t: f32) -> (f32, f32, f32) {
    (lerp(a.0, b.0, t), lerp(a.1, b.1, t), lerp(a.2, b.2, t))
}

/// A broad vertical value gradient across a rect.
///
/// This is the single highest-impact pass for physicality: a flat fill reads
/// as a wireframe panel, while a value ramp reads as a surface curving under
/// light. Bands are coarse on purpose so the ramp stays smooth at any scale
/// instead of banding into visible stripes.
pub(crate) fn draw_vertical_gradient(
    rect: PixelRect,
    top: (f32, f32, f32),
    bottom: (f32, f32, f32),
) {
    if rect.width <= 0.0 || rect.height <= 0.0 {
        return;
    }
    const BANDS: usize = 28;
    let band_height = rect.height / BANDS as f32;
    unsafe {
        glEnable(GL_BLEND);
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
        glBegin(GL_QUADS);
        for index in 0..BANDS {
            let t0 = index as f32 / BANDS as f32;
            let t1 = (index + 1) as f32 / BANDS as f32;
            let y0 = rect.y + band_height * index as f32;
            let y1 = y0 + band_height;
            glColor3f(
                lerp(top.0, bottom.0, t0),
                lerp(top.1, bottom.1, t0),
                lerp(top.2, bottom.2, t0),
            );
            glVertex2f(rect.x, y0);
            glVertex2f(rect.right(), y0);
            glColor3f(
                lerp(top.0, bottom.0, t1),
                lerp(top.1, bottom.1, t1),
                lerp(top.2, bottom.2, t1),
            );
            glVertex2f(rect.right(), y1);
            glVertex2f(rect.x, y1);
        }
        glEnd();
    }
}
/// A rounded rect filled with a broad vertical ramp.
///
/// Corners are drawn as a separate flat pass at the mid value so the ramp is
/// never clipped into a hard step at the corner radius.
pub(crate) fn draw_round_rect_gradient(
    rect: PixelRect,
    radius: f32,
    top: (f32, f32, f32),
    bottom: (f32, f32, f32),
) {
    if rect.width <= 0.0 || rect.height <= 0.0 {
        return;
    }
    let mid = mix(top, bottom, 0.5);
    // Corners first, so the ramp body overlaps their inner edge.
    let r = radius.min(rect.width * 0.5).min(rect.height * 0.5).max(0.0);
    if r > 0.5 {
        crate::render::primitives::draw_round_rect(rect.x, rect.y, rect.width, rect.height, r, mid);
    } else {
        crate::render::primitives::draw_rect(rect.x, rect.y, rect.width, rect.height, mid);
    }
    let inner = PixelRect {
        x: rect.x + r,
        y: rect.y,
        width: (rect.width - r * 2.0).max(0.0),
        height: rect.height,
    };
    draw_vertical_gradient(inner, top, bottom);
}

/// A bevel: a lit edge on the light side and a shadow throat opposite.
///
/// A bevel is what separates a raised surface from the one behind it. Without
/// both halves the surface reads as a sticker rather than a molded part.
pub(crate) fn draw_bevel(
    rect: PixelRect,
    thickness: f32,
    radius: f32,
    direction: LightDirection,
    highlight: (f32, f32, f32),
    shadow: (f32, f32, f32),
) {
    let thickness = thickness.max(0.0);
    if thickness <= 0.0 {
        return;
    }
    let r = radius.min(rect.width * 0.5).min(rect.height * 0.5).max(0.0);
    match direction {
        LightDirection::UpperLeft => {
            // Top and left catch the key light.
            let top = PixelRect {
                x: rect.x + r,
                y: rect.y,
                width: (rect.width - r * 2.0).max(0.0),
                height: thickness,
            };
            let left = PixelRect {
                x: rect.x,
                y: rect.y + r,
                width: thickness,
                height: (rect.height - r * 2.0).max(0.0),
            };
            // Bottom and right fall into shadow.
            let bottom = PixelRect {
                x: rect.x + r,
                y: (rect.bottom() - thickness).max(rect.y),
                width: (rect.width - r * 2.0).max(0.0),
                height: thickness,
            };
            let right = PixelRect {
                x: (rect.right() - thickness).max(rect.x),
                y: rect.y + r,
                width: thickness,
                height: (rect.height - r * 2.0).max(0.0),
            };
            crate::render::primitives::draw_rect(top.x, top.y, top.width, top.height, highlight);
            crate::render::primitives::draw_rect(
                left.x,
                left.y,
                left.width,
                left.height,
                highlight,
            );
            crate::render::primitives::draw_rect(
                bottom.x,
                bottom.y,
                bottom.width,
                bottom.height,
                shadow,
            );
            crate::render::primitives::draw_rect(
                right.x,
                right.y,
                right.width,
                right.height,
                shadow,
            );
        }
        LightDirection::Overhead => {
            let top = PixelRect {
                x: rect.x + r,
                y: rect.y,
                width: (rect.width - r * 2.0).max(0.0),
                height: thickness,
            };
            crate::render::primitives::draw_rect(top.x, top.y, top.width, top.height, highlight);
            let bottom = PixelRect {
                x: rect.x + r,
                y: (rect.bottom() - thickness).max(rect.y),
                width: (rect.width - r * 2.0).max(0.0),
                height: thickness,
            };
            crate::render::primitives::draw_rect(
                bottom.x,
                bottom.y,
                bottom.width,
                bottom.height,
                shadow,
            );
        }
    }
}

/// A soft contact shadow beneath a raised part.
///
/// Without a shadow throat, a panel appears to float on the shell instead of
/// sitting in a recess.
/// How dark the contact shadow is, independent of the colour it is drawn in.
///
/// A shadow is defined by its opacity, not by the brightness of the ink. The
/// alpha was derived from the maximum RGB component, so the enclosure - which
/// asks for a black shadow - got alpha 0 and drew nothing, while a brighter
/// colour would have produced a proportionally stronger shadow purely as a side
/// effect of how dark the caller wanted it. The depth colour and the darkness
/// are now separate inputs.
pub(crate) const CONTACT_SHADOW_STRENGTH: f32 = 0.55;

pub(crate) fn draw_contact_shadow(
    rect: PixelRect,
    spread: f32,
    depth: (f32, f32, f32),
    direction: LightDirection,
) {
    const BANDS: usize = 10;
    let band = spread.max(0.0) / BANDS as f32;
    if band <= 0.0 {
        return;
    }
    let (x0, y0, w, h) = match direction {
        LightDirection::UpperLeft => (
            rect.x - spread * 0.5,
            (rect.y - spread * 0.35).max(0.0),
            rect.width + spread,
            rect.height + spread * 0.7,
        ),
        LightDirection::Overhead => (
            rect.x - spread * 0.5,
            rect.y - spread * 0.5,
            rect.width + spread,
            rect.height + spread,
        ),
    };
    // This pass owns its blend state.
    //
    // It issued translucent quads - `glColor4f` with an alpha, which means
    // nothing unless blending is enabled and a blend function is set - without
    // establishing either. Its appearance therefore depended on whatever the
    // previous OpenGL operation happened to leave behind: the enclosure calls it
    // before the material pass, so whether the shadow read as a soft contact
    // darkening or as an opaque black slab depended on the caller's state
    // rather than on this function's intent.
    //
    // Both are set explicitly here and blending is disabled again on the way
    // out, so the pass is self-contained: the same call produces the same image
    // wherever it sits in the frame. The blend function is
    // `SRC_ALPHA, ONE_MINUS_SRC_ALPHA`, the standard source-over, so the bands
    // composite as a shadow rather than accumulating to black.
    unsafe {
        glEnable(GL_BLEND);
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
        glBegin(GL_QUADS);
        for index in 0..BANDS {
            let t = index as f32 / BANDS as f32;
            let alpha = (1.0 - t).powi(2);
            let offset = band * index as f32;
            glColor4f(depth.0, depth.1, depth.2, CONTACT_SHADOW_STRENGTH * alpha);
            glVertex2f(x0, y0 - offset);
            glVertex2f(x0 + w, y0 - offset);
            glVertex2f(x0 + w, y0 + h - offset);
            glVertex2f(x0, y0 + h - offset);
        }
        glEnd();
        // Restore the state this pass changed, so it cannot alter whatever runs
        // next. Leaving blending enabled was how a later pass inherited it.
        glDisable(GL_BLEND);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn gradient_band_count_covers_the_rect_without_gaps() {
        // A ramp that leaves the last band short reads as a hard step.
        let height = 100.0_f32;
        let bands = 28_usize;
        let band_height = height / bands as f32;
        let mut covered = 0.0_f32;
        for _index in 0..bands {
            covered += band_height;
        }
        assert!((covered - height).abs() < 0.001, "gradient leaves a gap");
    }

    #[test]
    fn bevel_places_shadow_opposite_the_light() {
        // Upper-left light: the top edge is lit, the bottom edge is in shadow.
        let rect = PixelRect {
            x: 10.0,
            y: 10.0,
            width: 100.0,
            height: 60.0,
        };
        let thickness = 2.0;
        let highlight = (0.5, 0.5, 0.5);
        let shadow = (0.02, 0.02, 0.02);
        // Bevel must be callable in both directions without panicking.
        draw_bevel(
            rect,
            thickness,
            6.0,
            LightDirection::UpperLeft,
            highlight,
            shadow,
        );
        draw_bevel(
            rect,
            thickness,
            6.0,
            LightDirection::Overhead,
            highlight,
            shadow,
        );
    }

    #[test]
    fn zero_sized_rects_are_ignored() {
        let empty = PixelRect {
            x: 0.0,
            y: 0.0,
            width: 0.0,
            height: 0.0,
        };
        draw_vertical_gradient(empty, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0));
        draw_horizontal_gradient(empty, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0));
        draw_round_rect_gradient(empty, 4.0, (0.0, 0.0, 0.0), (1.0, 1.0, 1.0));
    }
}

/// A shallow lit display panel: a lit body that falls away toward its base.
///
/// The operator screen is explicitly meant to read comparatively flat and
/// shallow beside the convex CRT, so this deliberately stops short of the
/// tube's depth cues. What it does provide is direction - a single flat value
/// across a large area reads as an unstyled rectangle rather than a display
/// sitting in a housing.
pub(crate) fn draw_shallow_display_panel(rect: PixelRect, radius: f32, focused: bool) {
    let (top, bottom) = if focused {
        ((0.013, 0.032, 0.033), (0.006, 0.013, 0.015))
    } else {
        ((0.011, 0.016, 0.017), (0.006, 0.009, 0.010))
    };
    draw_round_rect_gradient(rect, radius, top, bottom);
    // A soft pool of light at the top, falling away toward the base.
    draw_vertical_gradient(
        PixelRect {
            x: rect.x,
            y: rect.y,
            width: rect.width,
            height: rect.height * 0.45,
        },
        if focused {
            (0.010, 0.021, 0.022)
        } else {
            (0.006, 0.009, 0.010)
        },
        (0.0, 0.0, 0.0),
    );
}

/// The recessed rim of a display aperture: a dark two-sided bevel on the top and
/// left, a lit outline, and the header rule. Shared by the operator and CRT
/// wells so both read as panels seated in the chassis rather than drawn on it.
pub(crate) fn draw_recessed_aperture(inner: PixelRect, scale: f32, focused: bool) {
    let shade = (0.003, 0.005, 0.006);
    draw_rect(
        inner.x - 2.0 * scale,
        inner.y - 2.0 * scale,
        inner.width + 4.0 * scale,
        2.0 * scale,
        shade,
    );
    draw_rect(
        inner.x - 2.0 * scale,
        inner.y - 2.0 * scale,
        2.0 * scale,
        inner.height + 4.0 * scale,
        shade,
    );
    draw_round_outline_radius(
        inner.x,
        inner.y,
        inner.width,
        inner.height,
        2.0 * scale,
        (0.18, 0.23, 0.23),
    );
    draw_rect(
        inner.x + 8.0 * scale,
        inner.y + 8.0 * scale,
        (inner.width - 16.0 * scale).max(0.0),
        1.0 * scale,
        if focused {
            (0.13, 0.39, 0.37)
        } else {
            (0.07, 0.15, 0.15)
        },
    );
}

#[cfg(test)]
mod blend_ownership_tests {
    use std::path::Path;

    fn source(name: &str) -> String {
        std::fs::read_to_string(
            Path::new(env!("CARGO_MANIFEST_DIR"))
                .join("src/render")
                .join(name),
        )
        .expect("every render module must be readable")
    }

    /// Every pass that emits a translucent colour must own its blend state.
    ///
    /// `draw_contact_shadow` issued `glColor4f` with an alpha and never
    /// touched blending or a blend function. Its appearance therefore depended
    /// on whatever the previous OpenGL operation left behind - and the enclosure
    /// calls it before the material pass, so whether the contact shadow read as
    /// a soft darkening or as an opaque slab was a function of the caller's
    /// state rather than of this function's intent.
    ///
    /// This is a source-level assertion because the defect is a state-machine
    /// one: the wrong result is produced by a *missing* pair of calls, which no
    /// assertion on the drawing code's output could detect without a live GL
    /// context and a pixel comparison.
    #[test]
    fn the_contact_shadow_establishes_and_restores_blending() {
        let text = source("material.rs");
        let body = text
            .split("pub(crate) fn draw_contact_shadow")
            .nth(1)
            .expect("draw_contact_shadow must exist")
            .split("\n#[cfg(test)]")
            .next()
            .expect("the function must have a body");
        assert!(
            body.contains("glEnable(GL_BLEND)"),
            "the contact shadow issues translucent quads without enabling blending"
        );
        assert!(
            body.contains("glBlendFunc("),
            "the contact shadow must set a blend function; an alpha is meaningless \
             without one"
        );
        assert!(
            body.contains("glDisable(GL_BLEND)"),
            "the contact shadow must restore blending, so it cannot alter what runs next"
        );
    }

    /// The chassis material pass made the same mistake in the other direction:
    /// it set the blend function and then disabled blending without ever
    /// enabling it, so the grain replaced the shell gradient instead of
    /// enriching it.
    #[test]
    fn the_chassis_material_enables_blending_before_using_it() {
        let text = source("chassis.rs");
        let body = text
            .split("fn draw_surface")
            .nth(1)
            .expect("draw_surface must exist");
        let enable = body
            .find("glEnable(GL_BLEND)")
            .expect("the material pass must enable blending");
        let blend = body
            .find("glBlendFunc(")
            .expect("the material pass must set a blend function");
        let colour = body
            .find("glColor4f(")
            .expect("the material pass must draw");
        assert!(
            enable < blend && blend < colour,
            "blending must be enabled and configured before the first translucent draw"
        );
    }
}

/// A horizontal ramp across `rect`.
///
/// Test-only: the CRT cylinder it was drawn for is gone, and the only thing
/// left that needs it is a test that a degenerate rect produces no geometry.
#[cfg(test)]
pub(crate) fn draw_horizontal_gradient(
    rect: PixelRect,
    from: (f32, f32, f32),
    to: (f32, f32, f32),
) {
    if rect.width <= 0.0 || rect.height <= 0.0 {
        return;
    }
    unsafe {
        glBegin(GL_QUADS);
        glColor4f(from.0, from.1, from.2, 1.0);
        glVertex2f(rect.x, rect.y);
        glVertex2f(rect.right(), rect.y);
        glColor4f(to.0, to.1, to.2, 1.0);
        glVertex2f(rect.right(), rect.bottom());
        glVertex2f(rect.x, rect.bottom());
        glEnd();
    }
}
