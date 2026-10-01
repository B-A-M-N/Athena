//! Text rasterisation and recording for the OI scene.
//!
//! One glyph path, and the one recorder. Every pixel-text call in the scene
//! routes through `draw_and_record`, which draws and records what was actually
//! fitted — including the truncation it applied — so a span can only come from
//! the function that rasterises glyphs.

use super::compose::CODE_GLYPH_WIDTH;
use crate::render::chassis::{BitmapTextStyle, draw_bitmap_text_styled};

/// Draw text and record it under an explicit role.
///
/// # The recording is not optional
///
/// This is the *only* place a span is recorded, and it records after the glyph
/// draw. The scene surfaces used to call `publish("...")` by hand, which made
/// the published strings a second, independent description of the frame - and
/// one that could disagree with it. `draw_code_scene` published a file caption
/// it deliberately did not draw, and the acceptance gate read that as proof
/// the file was visible.
///
/// Folding the record into the rasteriser makes the disagreement impossible
/// rather than merely avoided: a string that is not drawn is not recorded, and
/// a string that is truncated is recorded as the *truncated* text with
/// `clipped` set, so a gate matching what was drawn can tell the difference
/// between "shown" and "claimed".
pub(crate) fn pixel_text_styled_as(
    x: f32,
    y: f32,
    value: &str,
    color: (f32, f32, f32),
    right: f32,
    style: BitmapTextStyle,
    role: super::surfaces::TextRole,
) {
    draw_and_record(
        (x, y),
        value,
        color,
        right,
        super::surfaces::CODE_GLYPH_SCALE,
        style,
        role,
    )
}

/// The one glyph path, and the one recorder.
pub(crate) fn draw_and_record(
    at: (f32, f32),
    value: &str,
    color: (f32, f32, f32),
    right: f32,
    scale: f32,
    style: BitmapTextStyle,
    role: super::surfaces::TextRole,
) {
    let (x, y) = at;
    let available = (right - x).max(0.0);
    let density = crate::render::primitives::current_density_scale();
    let advance = CODE_GLYPH_WIDTH * scale / density;
    let max_chars = (available / advance).floor() as usize;
    if max_chars == 0 {
        // Nothing was drawn. Recording a span here would be exactly the lie
        // this exists to remove: a caller asked for text, the width allowed
        // none, and the frame contains no glyphs at all.
        return;
    }
    let clipped = value.chars().count() > max_chars;
    let fitted = if clipped {
        if max_chars <= 3 {
            value.chars().take(max_chars).collect::<String>()
        } else {
            format!(
                "{}...",
                value
                    .chars()
                    .take(max_chars.saturating_sub(3))
                    .collect::<String>()
            )
        }
    } else {
        value.to_owned()
    };
    // Inside the high-density framebuffer, the caller's logical scale 1.0
    // maps to 1/density physical scale (the framebuffer is `density` times the
    // logical size), so the dot pitch shrinks with the density. The width
    // budget stays in logical scene coordinates.
    let density = crate::render::primitives::current_density_scale();
    let draw_scale = scale / density;
    draw_bitmap_text_styled(x, y, &fitted, draw_scale, color, right, style);
    let glyph_height = 9.0 * scale;
    super::surfaces::record_rendered(super::surfaces::RenderedTextSpan {
        text: value.to_owned(),
        visible_text: fitted,
        clipped,
        role,
        dest: (x, y, right, y + glyph_height),
    });
}

#[allow(dead_code)]
fn pixel_text_scaled(x: f32, y: f32, value: &str, color: (f32, f32, f32), right: f32, scale: f32) {
    draw_bitmap_text_styled(
        x,
        y,
        value,
        scale.max(1.0),
        color,
        right,
        BitmapTextStyle::Phosphor,
    );
}

/// Draw through the glyph atlas when the target carries one, recording the
/// span on the same path as the bitmap fallback.
///
/// The atlas's advance is per-face; the bitmap path's is the fixed OI cell.
/// When the atlas is absent — tests, headless, or a context without the
/// catalog — the bitmap path is the fallback, not a silent substitute.
pub(crate) fn atlas_draw_and_record(
    target: &super::target::OiTarget,
    at: (f32, f32),
    value: &str,
    color: (f32, f32, f32),
    right: f32,
    scale: f32,
    role: super::surfaces::TextRole,
) {
    let Some(atlas) = target.glyph_atlas() else {
        pixel_text_styled_as(
            at.0,
            at.1,
            value,
            color,
            right,
            BitmapTextStyle::Phosphor,
            role,
        );
        return;
    };
    let density = crate::render::primitives::current_density_scale();
    let metrics = atlas.metrics();
    let available = (right - at.0).max(0.0);
    let advance = metrics.advance / density;
    let max_chars = (available / advance).floor() as usize;
    if max_chars == 0 {
        return;
    }
    let clipped = value.chars().count() > max_chars;
    let fitted = if clipped {
        if max_chars <= 3 {
            value.chars().take(max_chars).collect::<String>()
        } else {
            format!(
                "{}...",
                value
                    .chars()
                    .take(max_chars.saturating_sub(3))
                    .collect::<String>()
            )
        }
    } else {
        value.to_owned()
    };
    atlas.draw_text(at.0, at.1, &fitted, color, density, scale);
    let glyph_height = metrics.line_height / density;
    super::surfaces::record_rendered(super::surfaces::RenderedTextSpan {
        text: value.to_owned(),
        visible_text: fitted,
        clipped,
        role,
        dest: (at.0, at.1, right, at.1 + glyph_height),
    });
}
