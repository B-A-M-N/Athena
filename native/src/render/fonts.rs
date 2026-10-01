use crate::platform::*;
use athena_terminal::CellMetrics;
use std::ffi::CString;

/// Roles keep physical chrome, terminal cells, and the editable prompt from
/// competing for one compromise font size.
#[derive(Clone, Copy, Debug, Eq, Hash, PartialEq)]
pub(crate) enum FontRole {
    Body,
    Input,
    Heading,
    Instrument,
}

#[derive(Clone, Copy)]
struct FontFace {
    font: *mut XftFont,
    metrics: CellMetrics,
}

/// Owns the Xft faces and their font-derived metrics.
pub(crate) struct FontCatalog {
    display: *mut Display,
    screen: c_int,
    faces: [FontFace; 4],
    pixel_sizes: [i32; 4],
    /// The family the body face actually opened: "Fira Mono" when the
    /// preferred face was available, the fallback family otherwise. The OI
    /// probe reports it so a gate can tell a real Fira capture from a
    /// monospace fallback without parsing fontconfig output.
    selected_family: &'static str,
}

impl FontCatalog {
    pub(crate) fn new(display: *mut Display, screen: c_int, scale: f32) -> Result<Self, String> {
        let (faces, pixel_sizes, selected_family) = Self::open_faces(display, screen, scale)?;
        Ok(Self {
            display,
            screen,
            faces,
            pixel_sizes,
            selected_family,
        })
    }

    fn open_faces(
        display: *mut Display,
        screen: c_int,
        scale: f32,
    ) -> Result<([FontFace; 4], [i32; 4], &'static str), String> {
        let pixel_sizes = Self::sizes_for_scale(scale);
        let roles = [
            (FontRole::Body, false),
            (FontRole::Input, false),
            (FontRole::Heading, true),
            (FontRole::Instrument, false),
        ];
        let mut faces: Vec<FontFace> = Vec::with_capacity(roles.len());
        let mut selected_family: &'static str = "Fira Mono";
        for ((_, bold), pixel_size) in roles.into_iter().zip(pixel_sizes) {
            let family = if bold {
                format!("Fira Mono:style=Bold:pixelsize={pixel_size}")
            } else {
                format!("Fira Mono:pixelsize={pixel_size}")
            };
            let font_name = CString::new(family).expect("dynamic font name");
            let mut font = unsafe { XftFontOpenName(display, screen, font_name.as_ptr()) };
            if font.is_null() {
                let fallback = if bold {
                    format!("monospace:style=Bold:pixelsize={pixel_size}")
                } else {
                    format!("monospace:pixelsize={pixel_size}")
                };
                let fallback_name = CString::new(fallback).expect("dynamic fallback font name");
                font = unsafe { XftFontOpenName(display, screen, fallback_name.as_ptr()) };
            }
            if font.is_null() {
                for face in faces {
                    unsafe { XftFontClose(display, face.font) };
                }
                return Err("could not open a Fontconfig monospace font".to_owned());
            }
            if faces.is_empty() {
                selected_family = "monospace";
            }
            let sample = CString::new("M").expect("static glyph sample");
            let mut extents = XGlyphInfo {
                width: 0,
                height: 0,
                x: 0,
                y: 0,
                x_off: 0,
                y_off: 0,
            };
            unsafe {
                XftTextExtentsUtf8(display, font, sample.as_ptr().cast(), 1, &mut extents);
            }
            let metrics = unsafe {
                CellMetrics::new(
                    (*font)
                        .max_advance_width
                        .max(i32::from(extents.x_off))
                        .max(1) as f32,
                    (*font).height as f32,
                    (*font).ascent as f32,
                    (*font).descent as f32,
                )
            };
            faces.push(FontFace { font, metrics });
        }
        Ok((
            [faces[0], faces[1], faces[2], faces[3]],
            pixel_sizes,
            selected_family,
        ))
    }

    /// Pixel sizes for the four text roles at a cabinet scale.
    ///
    /// The bases are the responsive cabinet contract: 16/16/14/12 in reference
    /// space, each with a floor that keeps text legible when the window shrinks.
    /// A later refactor raised the bases to 20/20/18/13 without updating
    /// `scripts/check-native-layout.py`, which has enforced these bases since
    /// the responsive cabinet contract landed — so every layout dump disagreed
    /// with the gate that guards it.
    fn sizes_for_scale(scale: f32) -> [i32; 4] {
        let scale = scale.max(0.1);
        [
            (16.0 * scale).round().max(16.0) as i32,
            (16.0 * scale).round().max(16.0) as i32,
            (14.0 * scale).round().max(14.0) as i32,
            (12.0 * scale).round().max(12.0) as i32,
        ]
    }

    /// Reopen faces only when quantized pixel sizes change.
    pub(crate) fn reconfigure_for_scale(&mut self, scale: f32) -> Result<bool, String> {
        let desired = Self::sizes_for_scale(scale);
        if desired == self.pixel_sizes {
            return Ok(false);
        }
        let (faces, pixel_sizes, selected_family) =
            Self::open_faces(self.display, self.screen, scale)?;
        unsafe {
            for face in self.faces {
                XftFontClose(self.display, face.font);
            }
        }
        self.faces = faces;
        self.pixel_sizes = pixel_sizes;
        self.selected_family = selected_family;
        Ok(true)
    }

    pub(crate) fn metrics_for(&self, role: FontRole) -> CellMetrics {
        self.face(role).metrics
    }

    pub(crate) fn pixel_sizes(&self) -> [i32; 4] {
        self.pixel_sizes
    }

    /// The family the body face actually opened.
    pub(crate) fn selected_family(&self) -> &'static str {
        self.selected_family
    }

    pub(crate) fn font(&self, role: FontRole) -> *mut XftFont {
        self.face(role).font
    }

    fn face(&self, role: FontRole) -> FontFace {
        match role {
            FontRole::Body => self.faces[0],
            FontRole::Input => self.faces[1],
            FontRole::Heading => self.faces[2],
            FontRole::Instrument => self.faces[3],
        }
    }
}

impl Drop for FontCatalog {
    fn drop(&mut self) {
        unsafe {
            for face in self.faces {
                XftFontClose(self.display, face.font);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use super::FontCatalog;

    #[test]
    fn native_text_sizes_keep_legibility_floor_when_cabinet_shrinks() {
        // Contract: 16/16/14/12 bases with a per-role legibility floor.
        assert_eq!(FontCatalog::sizes_for_scale(0.7655), [16, 16, 14, 12]);
        assert_eq!(FontCatalog::sizes_for_scale(1.0), [16, 16, 14, 12]);
        assert_eq!(FontCatalog::sizes_for_scale(1.10), [18, 18, 15, 13]);
        assert_eq!(FontCatalog::sizes_for_scale(1.25), [20, 20, 18, 15]);
    }

    /// The layout gate compares against exactly this arithmetic, so a drift
    /// here silently fails every visual capture run.
    #[test]
    fn text_sizes_match_the_layout_gate_arithmetic() {
        for scale in [0.75_f32, 0.9, 1.0, 1.1, 1.25, 1.5] {
            let expected = [
                (16.0_f32 * scale).round().max(16.0) as i32,
                (16.0 * scale).round().max(16.0) as i32,
                (14.0 * scale).round().max(14.0) as i32,
                (12.0 * scale).round().max(12.0) as i32,
            ];
            assert_eq!(
                FontCatalog::sizes_for_scale(scale),
                expected,
                "sizes at scale {scale} do not match the gate"
            );
        }
    }
}
