//! What the renderer published for the acceptance gates, per presented frame.
//!
//! The trajectory gate used to hardcode the character's size and the readout
//! column's width. A hardcoded number goes stale the moment the renderer's
//! geometry or layout changes, and then the gate reports collisions the pixels
//! do not contain - or, worse, passes ones it does. The renderer publishes
//! what it actually reserved, and the gates read that.

/// The character's measured half-extent, at the scale it was drawn at.
pub(crate) fn record_presented_extent(half_width: f32, half_height: f32) {
    EXTENT.with(|slot| slot.set((half_width, half_height)));
}

/// The measured half-extent of the character's last recorded frame.
pub(crate) fn presented_extent() -> (f32, f32) {
    EXTENT.with(|slot| slot.get())
}

/// The readout column's right edge for this frame.
pub(crate) fn record_presented_telemetry_right(right: f32) {
    TELEMETRY_RIGHT.with(|slot| slot.set(right));
}

/// The readout column's right edge on the last recorded frame.
pub(crate) fn presented_telemetry_right() -> f32 {
    TELEMETRY_RIGHT.with(|slot| slot.get())
}

/// The attention rail's rectangle for this frame, when drawn.
pub(crate) fn record_presented_rail(rail: Option<(f32, f32, f32, f32)>) {
    RAIL.with(|slot| *slot.borrow_mut() = rail);
}

/// The attention rail's rectangle on the last recorded frame, if drawn.
pub(crate) fn presented_rail() -> Option<(f32, f32, f32, f32)> {
    RAIL.with(|slot| *slot.borrow())
}

thread_local! {
    static EXTENT: std::cell::Cell<(f32, f32)> = const { std::cell::Cell::new((0.0, 0.0)) };
    static TELEMETRY_RIGHT: std::cell::Cell<f32> = const { std::cell::Cell::new(0.0) };
    static RAIL: std::cell::RefCell<Option<(f32, f32, f32, f32)>> =
        const { std::cell::RefCell::new(None) };
}
