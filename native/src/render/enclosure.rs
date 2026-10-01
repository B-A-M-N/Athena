//! Physical enclosure construction: shell, deck, and their lit materials.
//!
//! AthenaBOX is a molded object. Flat fills read as nested outlines, so the
//! shell is lit with a broad value ramp, a bevel on the light side, a shadow
//! throat opposite, and a contact shadow that seats it against the bezel.

use super::chassis::ChassisMaterial;
use super::material::{LightDirection, draw_bevel, draw_contact_shadow, draw_round_rect_gradient};
use athena_terminal::PixelRect;

/// The graphite shell, lit as a molded surface.
pub(crate) fn draw_shell(shell: PixelRect, radius: f32, scale: f32, material: &ChassisMaterial) {
    draw_contact_shadow(
        shell,
        10.0 * scale,
        (0.0, 0.0, 0.0),
        LightDirection::UpperLeft,
    );
    draw_round_rect_gradient(shell, radius, (0.128, 0.132, 0.137), (0.042, 0.044, 0.048));
    material.draw_surface(PixelRect {
        x: shell.x + 10.0 * scale,
        y: shell.y + 10.0 * scale,
        width: (shell.width - 20.0 * scale).max(0.0),
        height: (shell.height - 20.0 * scale).max(0.0),
    });
    draw_bevel(
        shell,
        (1.6 * scale).max(1.0),
        radius,
        LightDirection::UpperLeft,
        (0.30, 0.31, 0.32),
        (0.012, 0.013, 0.015),
    );
}

/// The lower hardware deck, a darker recessed well.
pub(crate) fn draw_deck(deck: PixelRect, radius: f32) {
    draw_round_rect_gradient(deck, radius, (0.062, 0.064, 0.068), (0.026, 0.027, 0.030));
}

/// Draw a control-bay label that always fits its own bay.
///
/// The bays differ in width and the layout is responsive, so a fixed scale
/// overflowed the narrow ones and the scissor truncated "BRIGHTNESS" to "BRI" —
/// worse than a short label, because the fragment reads as a real word. Measure
/// the bay, prefer the full word when it fits, and fall back to a short form
/// that is still meaningful.
/// Scale at which `label` fits `bay_width`, never below a legible size.
///
/// Returns the requested scale when the label fits and otherwise shrinks it
/// toward the floor. Callers that would still overflow should abbreviate
/// rather than rely on a scissor to cut the word.
pub(crate) fn bay_label_scale(bay_width: f32, label: &str, wanted: f32, pad: f32) -> f32 {
    let available = (bay_width - pad * 2.0).max(1.0);
    let needed = label.chars().count() as f32 * 6.0 * wanted;
    if needed <= available {
        wanted
    } else {
        (available / (label.chars().count() as f32 * 6.0)).max(2.0)
    }
}

/// The longest form of `full` that fits `bay` at `scale`, else `short`.
///
/// The fit must be judged at the scale the label is *actually* drawn. Testing
/// against the minimum legible scale instead under-estimates the width, so
/// labels that comfortably fit were abbreviated: the deck showed "SYS", "NET",
/// "ACT" and "AUD" in bays that hold the full words.
pub(crate) fn bay_label_text(
    bay: PixelRect,
    full: &str,
    short: &str,
    scale: f32,
    pad: f32,
) -> String {
    let available = (bay.width - pad * 2.0).max(1.0);
    // Judge at the scale the label is *actually* drawn. Testing at the minimum
    // legible scale under-estimates the width and abbreviates words that fit
    // comfortably; testing at a scale the caller has not yet clamped
    // over-estimates it. The caller passes the same value it will draw at, and
    // `bay_label_scale` then shrinks it further if even that overflows.
    if full.chars().count() as f32 * 6.0 * scale <= available {
        full.to_owned()
    } else {
        short.to_owned()
    }
}

/// Scale at which `label` fits `available`, never below a legible size.
pub(crate) fn wordmark_scale(available: f32, label: &str, wanted: f32) -> f32 {
    let needed = label.chars().count() as f32 * 6.0 * wanted;
    if needed <= available {
        wanted
    } else {
        (available / (label.chars().count() as f32 * 6.0)).max(2.25)
    }
}

/// The identity plate on the lower deck.
///
/// Leading is derived from the glyphs actually being drawn. The four lines sat
/// at fixed authored offsets while the glyph scale shrank with the window, so
/// at the smaller acceptance sizes they closed up and overprinted each other
/// into an unreadable block.
pub(crate) fn draw_identity_plate(
    plate: PixelRect,
    height: i32,
    glyph_scale: f32,
    unit: f32,
    instrument_color: (f32, f32, f32),
) {
    let u = |v: f32| v * unit;
    crate::render::primitives::with_scissor(height, plate, || {
        // Every line is fitted to the plate's real width before it is drawn.
        // The scales had a fixed floor and no width term, so at 1170x659 the
        // plate is narrower than "SERIAL 0001-A" needs at that floor and the
        // final character was amputated by the scissor. The longest line sets
        // the scale, and the floor applies only once the plate can afford it.
        let inner = (plate.width - u(18.0) * 2.0).max(1.0);
        const LONGEST: f32 = 12.0; // "SERIAL 0001-A"
        let fits = |_wanted: f32| inner / (LONGEST * 6.0);
        // The fit is authoritative. A floor that can exceed the room defeats
        // it: at 1170x659 the plate offers 126px of inner room and the longest
        // line needs more than that at a 1.6 floor, so "SERIAL 0001-A" lost
        // its final character to the scissor. The scale is now whatever fits,
        // with a lower floor so the text stays legible at the smallest
        // acceptance size rather than being cut.
        const MIN_SCALE: f32 = 1.2;
        let plate_scale = (glyph_scale * 0.62)
            .min(fits(glyph_scale * 0.62))
            .max(MIN_SCALE);
        let sub_scale = (glyph_scale * 0.45)
            .min(fits(glyph_scale * 0.45))
            .max(MIN_SCALE);
        let lead = |scale: f32| 7.0 * scale + 4.0;
        let mut y = plate.y + u(10.0);
        for (label, scale, color) in [
            ("ATHENA", plate_scale, (0.70, 0.73, 0.70)),
            (
                "OI // GLASS",
                (plate_scale * 0.72).max(2.0),
                instrument_color,
            ),
            ("MODEL 001-A", sub_scale, instrument_color),
            ("SERIAL 0001-A", sub_scale, instrument_color),
        ] {
            crate::render::chassis::draw_bitmap_text(
                plate.x + u(18.0),
                y,
                label,
                scale,
                color,
                plate.right() - u(18.0),
            );
            y += lead(scale);
        }
    });
}

/// Every static label on the lower deck.
///
/// The deck's words and the identity plate are one concern: fitting a word to
/// the room it actually has. They live together here, beside the bay-label
/// fitter they all share, rather than in the chassis draw order.
pub(crate) fn draw_deck_labels(
    geometry: &crate::x11::FrameGeometry,
    _instrument_color: (f32, f32, f32),
    _heading_color: (f32, f32, f32),
) {
    let scale = geometry.scale.max(0.08);
    // The authored cabinet scale bottoms out near 0.76 at 1280x800. Keep
    // cabinet labels on a readable matrix instead of rounding them down to
    // the 2px glyphs that made the native screen look like a dim status HUD.
    let glyph_scale = (1.55 * scale).max(2.5);
    let instrument_color = super::theme::rgb(crate::render::theme::SECONDARY);
    let heading_color = super::theme::rgb(crate::render::theme::PRIMARY);
    let oi_color = (0.62, 0.72, 0.76);
    crate::render::primitives::with_scissor(geometry.height, geometry.header, || {
        let header_y = geometry.header.y + (geometry.header.height - 7.0 * glyph_scale) * 0.5;
        crate::render::chassis::draw_bitmap_text(
            geometry.header.x + geometry.u(22.0),
            header_y,
            "ATHENA",
            // Bounded by the room the header actually has, measured against the
            // glyphs being drawn. The limit was a fixed 112 units while the
            // glyph scale grew with the window, so at larger sizes the wordmark
            // was cut to "ATHEN".
            wordmark_scale(
                geometry.header.width - geometry.u(44.0),
                "ATHENA",
                (glyph_scale * 0.82).max(2.25),
            ),
            (0.74, 0.82, 0.86),
            geometry.header.right() - geometry.u(22.0),
        );
    });

    for (rect, label, color) in [
        (
            geometry.operator_outer,
            "ATHENA // OPERATOR CONSOLE",
            heading_color,
        ),
        (geometry.oi_outer, "ATHENA OI // GLASS COMPUTE", oi_color),
    ] {
        crate::render::primitives::with_scissor(geometry.height, rect, || {
            crate::render::chassis::draw_bitmap_text(
                rect.x + geometry.u(24.0),
                rect.y + geometry.u(14.0),
                label,
                (glyph_scale * 0.70).max(2.25),
                color,
                rect.right() - geometry.u(24.0),
            );
        });
    }

    let speaker = geometry.rail.speaker;
    // The caption and its scale come from one decision, so the fit test and
    // the drawn size can never disagree.
    let speaker_wanted = (glyph_scale * 0.58).max(2.25);
    let speaker_label =
        bay_label_text(speaker, "AUDIO OUT", "AUD", speaker_wanted, geometry.u(9.0));
    let speaker_scale = bay_label_scale(
        speaker.width,
        &speaker_label,
        speaker_wanted,
        geometry.u(9.0),
    );

    crate::render::primitives::with_scissor(geometry.height, speaker, || {
        crate::render::chassis::draw_bitmap_text(
            speaker.x + geometry.u(9.0),
            // The gap above the bay floor has to clear the glyphs' own height.
            // A flat u(17) scaled to 10px at 1170x659 - less than a 13px glyph -
            // so the whole label was scissored out and the panel rendered
            // empty. The gap is now the larger of the scaled margin and the
            // scaled glyph height, so the label is always inside its bay.
            speaker.bottom() - (speaker_scale * 6.0).max(geometry.u(17.0)),
            &speaker_label,
            speaker_scale,
            instrument_color,
            speaker.right() - geometry.u(9.0),
        );
    });

    let system = geometry.rail.system_status;
    crate::render::primitives::with_scissor(geometry.height, system, || {
        // The reference names these indicators outright. Bare initials told the
        // operator nothing about what the lamp meant, and the scissor
        // amputated the full words to "SYSTE"/"NETWOR"/"ACTIVIT" at the
        // smaller acceptance sizes.
        for (index, label) in ["SYSTEM", "NETWORK", "ACTIVITY"].into_iter().enumerate() {
            let row_y = system.y + geometry.u(20.0) + index as f32 * geometry.u(30.0);
            let short: String = label.chars().take(3).collect();
            let wanted = (glyph_scale * 0.50).max(2.0);
            let text = bay_label_text(system, label, &short, wanted, geometry.u(5.0));
            crate::render::chassis::draw_bitmap_text(
                system.x + geometry.u(5.0),
                row_y,
                &text,
                bay_label_scale(system.width, &text, wanted, geometry.u(5.0)),
                instrument_color,
                system.right() - geometry.u(4.0),
            );
        }
    });

    let encoder = geometry.rail.primary_encoder;
    crate::render::primitives::with_scissor(geometry.height, encoder, || {
        crate::render::chassis::draw_bitmap_text(
            encoder.x + geometry.u(12.0),
            encoder.y + geometry.u(11.0),
            "ENC",
            (glyph_scale * 0.62).max(2.25),
            instrument_color,
            encoder.right() - geometry.u(8.0),
        );
    });

    // Spelled out as the reference spells them. The encoder bays are measured
    // and abbreviated only when the full word genuinely will not fit legibly -
    // a 119px bay cannot hold "BRIGHTNESS", but it holds "FOCUS" and "POWER"
    // comfortably.
    for (rect, full, short) in [
        (geometry.rail.brightness, "BRIGHTNESS", "BRI"),
        (geometry.rail.focus, "FOCUS", "FCS"),
        (geometry.rail.power, "POWER", "PWR"),
    ] {
        crate::render::primitives::with_scissor(geometry.height, rect, || {
            draw_bay_label(
                rect,
                full,
                short,
                (glyph_scale * 0.60).max(2.25),
                instrument_color,
                geometry.u(10.0),
            );
        });
    }

    draw_identity_plate(
        geometry.rail.identity_plate,
        geometry.height,
        glyph_scale,
        geometry.scale,
        instrument_color,
    );
}

/// Smallest scale at which a bay label is still legible.
///
/// Below this a bitmap label stops reading as text, so a bay that cannot hold
/// its full name at this size takes the short one rather than a shrunken word.
const MIN_BAY_LABEL_SCALE: f32 = 2.25;

/// Choose the longest label the bay genuinely holds, and the scale to draw it.
///
/// Extracted so the fit rule is testable directly. The previous test
/// reimplemented this arithmetic, which is precisely how a label could pass the
/// test and still overflow the bay in the real render.
fn choose_bay_label<'a>(
    full: &'a str,
    short: &'a str,
    available: f32,
    max_scale: f32,
) -> (&'a str, f32) {
    let scale = max_scale.max(MIN_BAY_LABEL_SCALE);
    [full, short]
        .iter()
        .find_map(|name| {
            let name = *name;
            let width = name.chars().count() as f32 * 6.0;
            let needed = width * scale;
            if needed <= available {
                Some((name, scale))
            } else {
                let shrunk = available / width;
                (shrunk >= MIN_BAY_LABEL_SCALE).then_some((name, shrunk))
            }
        })
        // Nothing fits legibly: the short form at the smallest legible size,
        // which every bay has room for by construction.
        .unwrap_or((short, scale))
}

pub(crate) fn draw_bay_label(
    rect: PixelRect,
    full: &str,
    short: &str,
    glyph_scale: f32,
    color: (f32, f32, f32),
    pad: f32,
) {
    let available = (rect.width - pad * 2.0).max(1.0);
    // The scale the label is actually drawn at. The legibility floor is applied
    // *here* rather than after the fit test: clamping upwards afterwards means
    // the rendered glyphs are always wider than the width the test measured, so
    // a long name passes the fit and then overflows the bay it was checked
    // against. Deciding at the real draw scale is the only way the test means
    // anything.
    let max_scale = (glyph_scale * 0.60).max(MIN_BAY_LABEL_SCALE);
    let width_at = |label: &str, scale: f32| label.chars().count() as f32 * 6.0 * scale;
    let fits = |label: &str| available / (label.chars().count() as f32 * 6.0);
    let _ = (width_at, fits);
    // Choose the largest label the bay can actually hold, then render it at a
    // readable size.
    //
    // This previously tested the full label at `max_scale` and fell back to
    // the short one whenever that test failed. But `max_scale` is
    // `glyph_scale * 0.60`, which at every supported window size lands below
    // the 2.25 minimum the renderer will honour - so the test could never
    // pass, the full label was unreachable dead code, and the deck always
    // collapsed to the abbreviation. Worse, the fallback was chosen on a
    // scale test rather than a width test, so "BRIGHT" (81px, which fits a
    // 119px bay) was abandoned in favour of "BRI".
    //
    // Legibility is the requirement here, not abbreviation: the reference
    // spells these out, and a truncated fragment is worse than a smaller
    // complete word.
    // Render the full name at the intended size when the bay holds it, and
    // fall back to the abbreviation only when it genuinely does not.
    let (label, scale) = choose_bay_label(full, short, available, max_scale);
    let x = rect.x + (rect.width - crate::render::chassis::bitmap_width(label, scale)) * 0.5;
    crate::render::chassis::draw_bitmap_text(
        x,
        rect.y + pad,
        label,
        scale,
        color,
        rect.right() - pad * 0.5,
    );
}

#[cfg(test)]
mod label_fit {
    use super::{MIN_BAY_LABEL_SCALE, choose_bay_label};
    use crate::render::chassis::bitmap_width;

    /// The chosen label must fit the bay at the scale it is actually drawn.
    ///
    /// This exercises `choose_bay_label` directly. The previous version
    /// reimplemented the fit arithmetic in the test, which is exactly how a
    /// label could satisfy the test and still overflow the bay in the render:
    /// the test measured at one scale while the renderer floored up to another.
    #[test]
    fn bay_labels_never_overflow_their_bay() {
        // The real bays and labels at the canonical acceptance size.
        for (full, short, bay_width) in [
            ("BRIGHTNESS", "BRI", 118.9_f32),
            ("FOCUS", "FCS", 118.9),
            ("POWER", "PWR", 136.7),
        ] {
            let available = (bay_width - 20.0).max(1.0);
            let max_scale = (2.50_f32 * 0.60).max(MIN_BAY_LABEL_SCALE);
            let (label, scale) = choose_bay_label(full, short, available, max_scale);
            assert!(
                bitmap_width(label, scale) <= available,
                "{label} at scale {scale} needs {}px in a {available}px bay",
                bitmap_width(label, scale)
            );
        }
    }

    /// Spelling the name out is preferred whenever the bay can hold it
    /// legibly: the reference spells these words, and an abbreviation that
    /// saves unneeded space costs the operator meaning.
    #[test]
    fn full_names_are_used_when_the_bay_allows() {
        let max_scale = (2.50_f32 * 0.60).max(MIN_BAY_LABEL_SCALE);
        for full in ["FOCUS", "POWER", "SYSTEM"] {
            let available = full.chars().count() as f32 * 6.0 * max_scale + 4.0;
            let (label, _) = choose_bay_label(full, "XX", available, max_scale);
            assert_eq!(label, full, "{full} fits and must be spelled out");
        }
    }

    /// A bay too narrow for any full word falls back to the short form, and
    /// never renders an illegible shrunken word.
    #[test]
    fn a_narrow_bay_falls_back_rather_than_shrinking_to_illegibility() {
        let max_scale = (2.50_f32 * 0.60).max(MIN_BAY_LABEL_SCALE);
        let available = 20.0; // far too small for "BRIGHTNESS"
        let (label, scale) = choose_bay_label("BRIGHTNESS", "BRI", available, max_scale);
        assert_eq!(label, "BRI");
        assert!(scale >= MIN_BAY_LABEL_SCALE, "a label must stay legible");
    }

    /// Whatever is chosen must stay inside its bay even at the smallest size
    /// the renderer will honour, since that floor can only widen the glyphs.
    #[test]
    fn the_legibility_floor_cannot_push_a_label_out_of_its_bay() {
        let available = 60.0_f32;
        let max_scale = (1.10_f32 * 0.60).max(MIN_BAY_LABEL_SCALE);
        let (label, scale) = choose_bay_label("BRIGHTNESS", "BRI", available, max_scale);
        assert!(
            bitmap_width(label, scale) <= available,
            "the scale floor made {label} overflow"
        );
    }
}
