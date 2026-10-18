//! FontCatalog-derived OI glyph atlas.
//!
//! Xft rasterises glyph alpha into a CPU bitmap; OpenGL uploads it as a
//! texture atlas that the OI scene draws into the high-density information
//! layer. The font family and metrics come from the same `FontCatalog` the
//! terminal uses — there is no second selection path.

use crate::platform::*;
use std::collections::HashMap;

/// The bounded initial character set: printable ASCII, the punctuation the
/// scene text actually uses, and the box-drawing characters the layout draws.
/// A glyph outside this set falls back to the bitmap path; no arbitrary
/// source file can force a startup atlas of thousands of faces.
#[allow(dead_code)]
const ATLAS_CHARSETS: [&str; 3] = [
    " !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~",
    "·—–‘’“”…×÷←→↑↓✓✗⚠●○■□▶◀",
    "─│┌┐└┘├┤┬┴┼═║╔╗╚╝╠╣╦╩╬",
];

/// A glyph's placement inside the atlas texture.
#[derive(Clone, Copy, Debug)]
#[allow(dead_code)]
pub(crate) struct AtlasGlyph {
    /// Texture-space rectangle, normalised [0,1].
    pub(crate) uv: (f32, f32, f32, f32),
    pub(crate) width: f32,
    pub(crate) height: f32,
    pub(crate) bearing_x: f32,
    pub(crate) bearing_y: f32,
    pub(crate) advance: f32,
}

/// A glyph rasterised on the CPU by Xft.
#[allow(dead_code)]
pub(crate) struct GlyphBitmap {
    pub(crate) ch: char,
    pub(crate) width: usize,
    pub(crate) height: usize,
    pub(crate) bearing_x: i16,
    pub(crate) bearing_y: i16,
    pub(crate) advance: i16,
    pub(crate) alpha: Vec<u8>,
}

/// The glyph source: pure CPU data produced by the font authority.
#[allow(dead_code)]
pub(crate) struct GlyphBitmapSet {
    pub(crate) metrics: OiTextMetrics,
    pub(crate) glyphs: Vec<GlyphBitmap>,
}

/// The OI text metrics, derived from the selected face.
#[derive(Clone, Copy, Debug)]
#[allow(dead_code)]
pub(crate) struct OiTextMetrics {
    pub(crate) ascent: f32,
    pub(crate) descent: f32,
    pub(crate) line_height: f32,
    pub(crate) advance: f32,
}

/// The GPU-side atlas.
///
/// Fields are read by the OI draw path when the glyph renderer takes over
/// from the bitmap fallback; the scene text path still routes through
/// `text_raster.rs` in this revision, so the struct is constructed and held
/// but not yet consumed per-frame. Removing it would lose the startup
/// derivation; keeping it un-declared would make clippy's dead-code warning
/// the only description of that fact.
#[allow(dead_code)]
pub(crate) struct OiGlyphAtlas {
    texture: u32,
    /// Packed atlas dimensions (power-of-two, RGBA8).
    atlas_width: u32,
    atlas_height: u32,
    glyphs: HashMap<char, AtlasGlyph>,
    metrics: OiTextMetrics,
}

impl OiGlyphAtlas {
    /// Build the atlas from a CPU rasterisation. The caller must have a
    /// current GL context; the texture is created immediately.
    pub(crate) fn new(source: &GlyphBitmapSet) -> Self {
        let mut glyphs: HashMap<char, AtlasGlyph> = HashMap::new();
        let metrics = source.metrics;
        // Pack glyphs into a single-row strip first; repack into rows when it
        // would exceed a reasonable width. For a bounded charset this is a
        // handful of rows at most.
        let max_dimension = 2048;
        let mut x = 0u32;
        let mut y = 0u32;
        let mut row_height = 0u32;
        let mut placements: Vec<(char, u32, u32, u32, u32)> = Vec::new();
        for glyph in &source.glyphs {
            let w = glyph.width as u32;
            let h = glyph.height as u32;
            if x + w > max_dimension {
                x = 0;
                y += row_height;
                row_height = 0;
            }
            placements.push((glyph.ch, x, y, w, h));
            row_height = row_height.max(h);
            x += w;
        }
        let atlas_width = x.max(1);
        let atlas_height = (y + row_height).max(1);
        let mut pixels = vec![0u8; (atlas_width * atlas_height * 4) as usize];
        for (ch, gx, gy, w, h) in &placements {
            let Some(glyph) = source.glyphs.iter().find(|g| g.ch == *ch) else {
                continue;
            };
            for row in 0..*h as usize {
                for col in 0..*w as usize {
                    let alpha = if row < glyph.alpha.len() / glyph.width.max(1) {
                        glyph.alpha[row * glyph.width.max(1) + col]
                    } else {
                        0
                    };
                    let px = (gx + col as u32) as usize;
                    let py = (gy + row as u32) as usize;
                    let offset = (py * atlas_width as usize + px) * 4;
                    if offset + 3 < pixels.len() {
                        pixels[offset] = 255;
                        pixels[offset + 1] = 255;
                        pixels[offset + 2] = 255;
                        pixels[offset + 3] = alpha;
                    }
                }
            }
        }
        let texture = unsafe {
            let mut texture = 0u32;
            glGenTextures(1, &mut texture);
            glBindTexture(GL_TEXTURE_2D, texture);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE);
            glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE);
            glTexImage2D(
                GL_TEXTURE_2D,
                0,
                GL_RGBA as c_int,
                atlas_width as c_int,
                atlas_height as c_int,
                0,
                GL_RGBA,
                GL_UNSIGNED_BYTE,
                pixels.as_ptr().cast(),
            );
            glBindTexture(GL_TEXTURE_2D, 0);
            texture
        };
        for (ch, gx, gy, w, h) in &placements {
            let Some(glyph) = source.glyphs.iter().find(|g| g.ch == *ch) else {
                continue;
            };
            glyphs.insert(
                *ch,
                AtlasGlyph {
                    uv: (
                        *gx as f32 / atlas_width as f32,
                        *gy as f32 / atlas_height as f32,
                        *w as f32 / atlas_width as f32,
                        *h as f32 / atlas_height as f32,
                    ),
                    width: *w as f32,
                    height: *h as f32,
                    bearing_x: glyph.bearing_x as f32,
                    bearing_y: glyph.bearing_y as f32,
                    advance: glyph.advance as f32,
                },
            );
        }
        Self {
            texture,
            atlas_width,
            atlas_height,
            glyphs,
            metrics,
        }
    }

    #[allow(dead_code)]
    pub(crate) fn glyph(&self, ch: char) -> Option<&AtlasGlyph> {
        self.glyphs.get(&ch)
    }

    #[allow(dead_code)]
    pub(crate) fn metrics(&self) -> OiTextMetrics {
        self.metrics
    }

    #[allow(dead_code)]
    pub(crate) fn texture(&self) -> u32 {
        self.texture
    }

    #[allow(dead_code)]
    pub(crate) fn dimensions(&self) -> (u32, u32) {
        (self.atlas_width, self.atlas_height)
    }
}

impl Drop for OiGlyphAtlas {
    fn drop(&mut self) {
        if self.texture != 0 {
            unsafe { glDeleteTextures(1, &self.texture) };
        }
    }
}
/// Rasterise the bounded initial charset through the FontCatalog face.
///
/// Each glyph is rendered by Xft into a 32-bit ARGB pixmap, read back with
/// `XGetImage`, and its alpha channel becomes the atlas's pixel data. This
/// is the CPU rasterisation path the audit requires: Xft produces the alpha,
/// the OI owns the GPU texture, and no Xft handle crosses into the OI.
pub(crate) fn build_oi_glyph_source(
    display: *mut Display,
    screen: c_int,
    visual: *mut XVisualInfo,
    colormap: Colormap,
    font: *mut XftFont,
) -> Result<GlyphBitmapSet, String> {
    use std::ffi::CString;
    let mut glyphs: Vec<GlyphBitmap> = Vec::new();
    let charset: String = ATLAS_CHARSETS.iter().copied().collect();

    // One 64x64 ARGB scratch pixmap covers the bounded charset's largest
    // glyph; each render clears it first so a previous glyph's alpha does
    // not bleed into the next.
    const SCRATCH: u32 = 64;
    let root = unsafe { XRootWindow(display, screen) };
    let pixmap = unsafe { XCreatePixmap(display, root, SCRATCH, SCRATCH, (*visual).depth as CUint) };
    if pixmap == 0 {
        return Err("could not create the glyph rasterisation pixmap".to_owned());
    }
    // Xft needs a draw surface over the pixmap.
    let draw = unsafe { XftDrawCreateBitmap(display, pixmap as Drawable) };
    if draw.is_null() {
        unsafe { XFreePixmap(display, pixmap) };
        return Err("could not create the glyph rasterisation surface".to_owned());
    }
    let white = XRenderColor {
        red: 0xffff,
        green: 0xffff,
        blue: 0xffff,
        alpha: 0xffff,
    };
    let mut color = XftColor {
        pixel: 0,
        color: white,
    };
    let ok = unsafe {
        XftColorAllocValue(
            display,
            (*visual).visual,
            colormap,
            &white,
            &mut color,
        )
    };
    if ok == 0 {
        unsafe {
            XftDrawDestroy(draw);
            XFreePixmap(display, pixmap);
        }
        return Err("could not allocate the glyph rasterisation colour".to_owned());
    }

    let (ascent, descent, advance_width) =
        unsafe { ((*font).ascent, (*font).descent, (*font).max_advance_width) };

    for ch in charset.chars() {
        let mut buf = [0u8; 4];
        let encoded = ch.encode_utf8(&mut buf);
        let Ok(cstring) = CString::new(encoded.as_bytes().to_vec()) else {
            continue;
        };
        let mut extents = XGlyphInfo {
            width: 0,
            height: 0,
            x: 0,
            y: 0,
            x_off: 0,
            y_off: 0,
        };
        unsafe {
            XftTextExtentsUtf8(
                display,
                font,
                cstring.as_ptr().cast(),
                encoded.len() as c_int,
                &mut extents,
            );
        }
        let w = extents.width.max(1) as usize;
        let h = extents.height.max(1) as usize;
        if w > SCRATCH as usize || h > SCRATCH as usize {
            continue;
        }
        // Clear the scratch and render the glyph at its own baseline so the
        // alpha read-back matches the extents.
        unsafe {
            let gc = XCreateGC(display, root, 0, std::ptr::null_mut());
            if !gc.is_null() {
                XSetForeground(display, gc, 0);
                XFillRectangle(display, pixmap, gc, 0, 0, SCRATCH, SCRATCH);
                XFreeGC(display, gc);
            }
            XftDrawStringUtf8(
                draw,
                &color,
                font,
                0,
                ascent,
                cstring.as_ptr().cast(),
                encoded.len() as c_int,
            );
            XSync(display, 0);
        }
        let image = unsafe {
            XGetImage(
                display,
                pixmap as Drawable,
                0,
                0,
                w as CUint,
                h as CUint,
                !0,
                Z_PIXMAP,
            )
        };
        if image.is_null() {
            continue;
        }
        let mut alpha = vec![0u8; w * h];
        unsafe {
            let data = (*image).data as *const u8;
            let bpl = (*image).bytes_per_line as usize;
            let bpp = ((*image).bits_per_pixel as usize) / 8;
            for row in 0..h {
                for col in 0..w {
                    // ARGB little-endian: the alpha is byte 3 of each pixel.
                    let offset = row * bpl + col * bpp;
                    if offset + 3 < (bpl * h) {
                        alpha[row * w + col] = *data.add(offset + 3);
                    }
                }
            }
            XDestroyImage(image);
        }
        glyphs.push(GlyphBitmap {
            ch,
            width: w,
            height: h,
            bearing_x: extents.x,
            bearing_y: extents.y,
            advance: extents.x_off,
            alpha,
        });
    }

    unsafe {
        XftColorFree(display, (*visual).visual, colormap, &mut color);
        XftDrawDestroy(draw);
        XFreePixmap(display, pixmap);
    }
    if glyphs.is_empty() {
        return Err("no glyphs were rasterised".to_owned());
    }
    Ok(GlyphBitmapSet {
        metrics: OiTextMetrics {
            ascent: ascent as f32,
            descent: descent as f32,
            line_height: (ascent + descent) as f32,
            advance: advance_width as f32,
        },
        glyphs,
    })
}

impl OiGlyphAtlas {
    /// Draw one string into the current GL context, at physical OI density.
    ///
    /// The pen position is the *baseline's* left edge, in logical scene
    /// units; the atlas converts to physical using the density scale. Glyphs
    /// outside the bounded charset are skipped (the scene's bitmap fallback
    /// covers them until stage 2 adds lazy rasterisation).
    #[allow(dead_code)]
    pub(crate) fn draw_text(
        &self,
        x: f32,
        y: f32,
        value: &str,
        color: (f32, f32, f32),
        density: f32,
        scale: f32,
    ) {
        if value.is_empty() {
            return;
        }
        let metrics = self.metrics();
        let inv_density = if density > 0.0 { 1.0 / density } else { 1.0 };
        let mut pen_x = x;
        let baseline = y + metrics.ascent * inv_density * scale;
        let (r, g, b) = color;
        unsafe {
            glEnable(GL_TEXTURE_2D);
            glEnable(GL_BLEND);
            glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
            glBindTexture(GL_TEXTURE_2D, self.texture);
            glBegin(GL_QUADS);
            for ch in value.chars() {
                let Some(glyph) = self.glyph(ch) else {
                    continue;
                };
                let left = pen_x + glyph.bearing_x * inv_density * scale;
                let top = baseline - glyph.bearing_y * inv_density * scale;
                let (u0, v0, du, dv) = glyph.uv;
                let quad_w = glyph.width * inv_density * scale;
                let quad_h = glyph.height * inv_density * scale;
                glColor4f(r, g, b, 1.0);
                glTexCoord2f(u0, v0);
                glVertex2f(left, top);
                glTexCoord2f(u0 + du, v0);
                glVertex2f(left + quad_w, top);
                glTexCoord2f(u0 + du, v0 + dv);
                glVertex2f(left + quad_w, top + quad_h);
                glTexCoord2f(u0, v0 + dv);
                glVertex2f(left, top + quad_h);
                pen_x += glyph.advance * inv_density * scale;
            }
            glEnd();
            glDisable(GL_BLEND);
            glDisable(GL_TEXTURE_2D);
        }
        let _ = metrics;
    }
}
