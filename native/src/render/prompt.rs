use crate::input::InputBuffer;

use super::primitives::{draw_rect, with_scissor};
use super::text::{FontRole, TextRenderer};
use super::theme::{PRIMARY, SECONDARY};
use crate::platform::*;
use crate::x11::*;
use crate::{Projection, VisualMode};

/// Render the operator instrument and semantic labels. Layout is owned here;
/// x11.rs only forwards input and invalidation events to the compositor.
pub(crate) fn draw_status_text(
    text: &TextRenderer,
    geometry: &FrameGeometry,
    projection: &Projection,
    focused: bool,
    input: &InputBuffer,
    draw_cursor: bool,
) {
    let input_role = if geometry.compact {
        FontRole::Instrument
    } else {
        FontRole::Input
    };
    let prompt_layout = PromptLayout::from_rect(
        geometry.prompt,
        text.metrics_for(input_role),
        text.metrics_for(FontRole::Instrument),
        geometry.prompt_padding_y,
        geometry.prompt_gap,
        geometry.prompt_bottom_padding,
        !geometry.compact,
    );
    debug_assert!(prompt_layout.rows_fit(geometry.prompt_bottom_padding));
    let content_width =
        (geometry.prompt.width as c_int - geometry.prompt_padding_x as c_int * 2).max(1);
    let input_value = format!("{}{}", input.text(), input.composition());
    let prefix = "ATHENA ";
    let (displayed, _display_cursor) = crate::x11::fit_input_in(
        text,
        input_role,
        &input_value,
        input.cursor(),
        (content_width - text.text_width_in(input_role, prefix)).max(1),
    );
    let prompt_x = geometry.prompt.x as c_int + geometry.prompt_padding_x as c_int;
    let input_line = format!("{prefix}{displayed}");
    text.draw_in(
        input_role,
        prompt_x,
        prompt_layout.input_row.baseline as c_int,
        &input_line,
        if focused { PRIMARY } else { SECONDARY },
    );
    // Hardware cursor cadence is intentionally stepped: it reads as a
    // terminal cursor, not a smooth web animation. A zero phase keeps the
    // cursor visible for deterministic still captures.
    if draw_cursor {
        draw_status_cursor(text, geometry, focused, input, 0.0);
    }
    let status = crate::x11::fit_text_in(
        text,
        FontRole::Instrument,
        human_status(projection),
        content_width,
    );
    text.draw_in(
        FontRole::Instrument,
        prompt_x,
        prompt_layout.status_row.baseline as c_int,
        &status,
        if focused { PRIMARY } else { SECONDARY },
    );
    if let Some(hint_row) = prompt_layout.hint_row {
        let hint = crate::x11::fit_text_in(
            text,
            FontRole::Instrument,
            "↑↓ SCROLL  ←→ EDIT  CTRL-C CANCEL",
            content_width,
        );
        text.draw_in(
            FontRole::Instrument,
            prompt_x,
            hint_row.baseline as c_int,
            &hint,
            SECONDARY,
        );
    }
}

pub(crate) fn draw_status_cursor(
    text: &TextRenderer,
    geometry: &FrameGeometry,
    focused: bool,
    input: &InputBuffer,
    phase: f32,
) {
    if !focused || (phase > 0.0 && (phase * 2.0).floor() as i32 % 2 != 0) {
        return;
    }
    let input_role = if geometry.compact {
        FontRole::Instrument
    } else {
        FontRole::Input
    };
    let prompt_layout = PromptLayout::from_rect(
        geometry.prompt,
        text.metrics_for(input_role),
        text.metrics_for(FontRole::Instrument),
        geometry.prompt_padding_y,
        geometry.prompt_gap,
        geometry.prompt_bottom_padding,
        !geometry.compact,
    );
    let content_width =
        (geometry.prompt.width as c_int - geometry.prompt_padding_x as c_int * 2).max(1);
    let input_value = format!("{}{}", input.text(), input.composition());
    let prefix = "ATHENA ";
    let (displayed, display_cursor) = crate::x11::fit_input_in(
        text,
        input_role,
        &input_value,
        input.cursor(),
        (content_width - text.text_width_in(input_role, prefix)).max(1),
    );
    let prompt_x = geometry.prompt.x as c_int + geometry.prompt_padding_x as c_int;
    let cursor_prefix: String = displayed.chars().take(display_cursor).collect();
    let cursor_x = prompt_x + text.text_width_in(input_role, &format!("{prefix}{cursor_prefix}"));
    with_scissor(geometry.height, geometry.prompt, || {
        draw_rect(
            cursor_x as f32,
            prompt_layout.input_row.top + geometry.u(2.0),
            geometry.u(2.0).max(1.0),
            (prompt_layout.input_row.height - geometry.u(4.0)).max(2.0),
            (0.70, 0.82, 0.86),
        );
    });
}

/// The operator-facing state for the prompt deck.
///
/// This mapping is presentation, not schema: it reads projection truth and
/// decides what the operator is told. The bridge check matters because the
/// reader publishes DISCONNECTED when the link ends rather than ERROR, and
/// matching only "ERROR" left a lost bridge reading as READY.
pub(crate) fn prompt_state(projection: &Projection) -> &'static str {
    let mode = VisualMode::from_projection(projection);
    let status = projection.status.to_ascii_lowercase();
    let bridge = projection.bridge_status.to_ascii_lowercase();
    if bridge.contains("error") || bridge.contains("disconnect") || status.contains("disconnect") {
        return "DISCONNECTED";
    }
    if matches!(mode, VisualMode::Failure) || status.contains("fail") || status == "blocked" {
        "FAILURE"
    } else if matches!(mode, VisualMode::Approval) || status.contains("approval") {
        "APPROVAL"
    } else if mode.is_active() || status.contains("work") || status.contains("execut") {
        "WORKING"
    } else {
        "READY"
    }
}

fn human_status(projection: &Projection) -> &'static str {
    match prompt_state(projection) {
        "APPROVAL" => "WAITING APPROVAL",
        "DISCONNECTED" => "BRIDGE DISCONNECTED",
        "FAILURE"
            if projection
                .verification
                .status
                .eq_ignore_ascii_case("failed") =>
        {
            "VERIFICATION FAILED"
        }
        "FAILURE" if projection.failure.kind == "model_routing" => "MODEL ROUTING FAILED",
        "FAILURE" => "TASK FAILED",
        "READY" => "ATHENA READY",
        _ => "ATHENA WORKING",
    }
}
