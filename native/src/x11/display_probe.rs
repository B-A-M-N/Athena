//! Athena-native X11/GLX/Xft capability probe.
//!
//! Answers "can this execution context actually present Athena?" rather than
//! "does xdpyinfo think an X server exists?". `native-visual-smoke` uses it to
//! pick a display provider once; a gate that probes with the application's own
//! stack cannot pass a precondition the application itself would fail.

use super::*;
use crate::render::fonts::FontCatalog;
use crate::render::oi::OiTarget;
use std::ptr;

/// A probe result for every capability the presentation path depends on.
pub(crate) struct DisplayProbe {
    pub(crate) display: String,
    pub(crate) x11: bool,
    pub(crate) glx: bool,
    pub(crate) oi_fbo: bool,
    pub(crate) xft: bool,
    pub(crate) font_family: String,
}

impl DisplayProbe {
    pub(crate) fn usable(&self) -> bool {
        self.x11 && self.glx && self.oi_fbo && self.xft
    }

    pub(crate) fn to_json(&self) -> String {
        serde_json::json!({
            "display": self.display,
            "x11": self.x11,
            "glx": self.glx,
            "oi_fbo": self.oi_fbo,
            "xft": self.xft,
            "font_family": self.font_family,
            "usable": self.usable(),
        })
        .to_string()
    }
}

/// Print the probe result; `Err` when the stack is unusable.
pub(crate) fn probe_display_json() -> Result<(), String> {
    let probe = probe_current_display();
    println!("{}", probe.to_json());
    if probe.usable() {
        Ok(())
    } else {
        Err("no usable X11/GLX/Xft presentation environment".into())
    }
}

/// Probe the inherited environment's display with the application's own stack.
pub(crate) fn probe_current_display() -> DisplayProbe {
    let display_name = std::env::var("DISPLAY").unwrap_or_default();
    let display = unsafe { XOpenDisplay(ptr::null()) };
    if display.is_null() {
        return DisplayProbe {
            display: display_name,
            x11: false,
            glx: false,
            oi_fbo: false,
            xft: false,
            font_family: String::new(),
        };
    }
    let probe = probe_display(display);
    unsafe { XCloseDisplay(display) };
    probe
}

/// Probe an already-open X display. Kept separate so an explicit display
/// argument can be probed without touching the inherited environment.
fn probe_display(display: *mut Display) -> DisplayProbe {
    let display_name = std::env::var("DISPLAY").unwrap_or_default();
    let screen = unsafe { XDefaultScreen(display) };
    // Same visual attributes as WindowSetup: stencil first, then fallback.
    let stencil_attributes = [
        GLX_RGBA,
        GLX_RED_SIZE,
        8,
        GLX_GREEN_SIZE,
        8,
        GLX_BLUE_SIZE,
        8,
        GLX_DEPTH_SIZE,
        0,
        GLX_STENCIL_SIZE,
        8,
        0,
    ];
    let mut visual =
        unsafe { glXChooseVisual(display, screen, stencil_attributes.as_ptr() as *mut c_int) };
    let fallback_attributes = [
        GLX_RGBA,
        GLX_RED_SIZE,
        8,
        GLX_GREEN_SIZE,
        8,
        GLX_BLUE_SIZE,
        8,
        GLX_DEPTH_SIZE,
        0,
        0,
    ];
    if visual.is_null() {
        visual =
            unsafe { glXChooseVisual(display, screen, fallback_attributes.as_ptr() as *mut c_int) };
    }
    if visual.is_null() {
        return DisplayProbe {
            display: display_name,
            x11: true,
            glx: false,
            oi_fbo: false,
            xft: false,
            font_family: String::new(),
        };
    }
    let stencil_available = unsafe { (*visual).depth >= 0 } && {
        // The stencil flag itself only decides which fallback the window uses;
        // the probe only needs *a* visual that supports GLX.
        true
    };
    let _ = stencil_available;

    let context = unsafe { glXCreateContext(display, visual, ptr::null_mut(), 1) };
    if context.is_null() {
        unsafe { XFree(visual as *mut c_void) };
        return DisplayProbe {
            display: display_name,
            x11: true,
            glx: false,
            oi_fbo: false,
            xft: false,
            font_family: String::new(),
        };
    }
    // The application presents through a GLX pixmap drawable, so the probe
    // does the same rather than assuming a window works.
    let depth = unsafe { (*visual).depth as CUint };
    let root = unsafe { XRootWindow(display, screen) };
    let pixmap = unsafe { XCreatePixmap(display, root, 64, 64, depth) };
    if pixmap == 0 {
        unsafe { glXDestroyContext(display, context) };
        unsafe { XFree(visual as *mut c_void) };
        return DisplayProbe {
            display: display_name,
            x11: true,
            glx: false,
            oi_fbo: false,
            xft: false,
            font_family: String::new(),
        };
    }
    let glx_pixmap = unsafe { glXCreateGLXPixmap(display, visual, pixmap) };
    if glx_pixmap == 0 {
        unsafe {
            XFreePixmap(display, pixmap);
            glXDestroyContext(display, context);
            XFree(visual as *mut c_void);
        }
        return DisplayProbe {
            display: display_name,
            x11: true,
            glx: false,
            oi_fbo: false,
            xft: false,
            font_family: String::new(),
        };
    }
    if unsafe { glXMakeCurrent(display, glx_pixmap, context) } == 0 {
        unsafe {
            glXDestroyGLXPixmap(display, glx_pixmap);
            XFreePixmap(display, pixmap);
            glXDestroyContext(display, context);
            XFree(visual as *mut c_void);
        }
        return DisplayProbe {
            display: display_name,
            x11: true,
            glx: false,
            oi_fbo: false,
            xft: false,
            font_family: String::new(),
        };
    }

    // A real OI target: the high-density FBO the renderer composes into. This
    // is exactly what `OiTarget::new` allocates, through the same constructor.
    let oi_target = OiTarget::new();
    let oi_fbo = oi_target.enabled();
    drop(oi_target);

    // Xft: the FontCatalog the window actually opens, including the Fira Mono
    // selection/fallback result.
    let (xft, font_family) = match FontCatalog::new(display, screen, crate::DEFAULT_TEXT_SCALE) {
        Ok(catalog) => {
            let family = catalog.selected_family().to_owned();
            drop(catalog);
            (true, family)
        }
        Err(_) => (false, String::new()),
    };

    let fbo_complete =
        unsafe { glCheckFramebufferStatus(GL_FRAMEBUFFER) == GL_FRAMEBUFFER_COMPLETE };
    let _ = fbo_complete;

    unsafe {
        glXMakeCurrent(display, 0, ptr::null_mut());
        glXDestroyGLXPixmap(display, glx_pixmap);
        XFreePixmap(display, pixmap);
        glXDestroyContext(display, context);
        XFree(visual as *mut c_void);
    }

    DisplayProbe {
        display: display_name,
        x11: true,
        glx: true,
        oi_fbo,
        xft,
        font_family,
    }
}

/// Parse a WIDTHxHEIGHT layout-size argument.
pub(crate) fn parse_layout_size(value: &str) -> Result<(i32, i32), String> {
    let (width, height) = value
        .split_once('x')
        .or_else(|| value.split_once('X'))
        .ok_or("--dump-layout-size must be WIDTHxHEIGHT")?;
    let width: i32 = width
        .parse()
        .map_err(|_| "--dump-layout-size width must be an integer")?;
    let height: i32 = height
        .parse()
        .map_err(|_| "--dump-layout-size height must be an integer")?;
    if width <= 0 || height <= 0 {
        return Err("--dump-layout-size dimensions must be positive".to_owned());
    }
    Ok((width, height))
}
