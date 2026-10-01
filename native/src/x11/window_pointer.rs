//! Pointer, selection, and window-gesture translation for the X11 runtime.

use std::time::{Duration, Instant};

/// How long two presses may be apart to count as a double-click.
const DOUBLE_CLICK_WINDOW: std::time::Duration = std::time::Duration::from_millis(400);

/// How far apart two presses may be and still count as a double-click.
const DOUBLE_CLICK_SLOP: i32 = 6;

/// The previous transcript press, for double-click detection.
#[derive(Clone, Copy, Debug)]
pub(crate) struct TranscriptClick {
    pub(crate) at: Instant,
    pub(crate) x: i32,
    pub(crate) y: i32,
}

/// The transcript's laid-out lines and row height, for pointer hit-testing.
fn transcript_hit_lines(
    context: &PointerEventContext<'_>,
    geometry: &FrameGeometry,
) -> (
    Vec<crate::render::transcript_selection::TranscriptLine>,
    f32,
    f32,
) {
    let body = context.metrics.body;
    (
        crate::render::transcript::laid_out_lines(
            context.projection,
            geometry.operator_viewport,
            body,
            context.metrics.heading,
        ),
        body.height,
        // The measured glyph advance, so hit-testing resolves the same column
        // the renderer drew. Selection geometry that disagrees with the
        // displayed text is worse than no selection at all.
        body.width,
    )
}

/// Lines the transcript moves per wheel notch.
///
/// Three matches the terminal's own scroll granularity, so the wheel feels the
/// same wherever the pointer is.
const SCROLL_LINES: i32 = 3;

use super::*;

pub(crate) struct PointerEventContext<'a> {
    pub(crate) display: *mut Display,
    pub(crate) window: Window,
    pub(crate) core: &'a mut NativeTerminalCore,
    pub(crate) projection: &'a mut Projection,
    pub(crate) writer: &'a mut std::fs::File,
    pub(crate) input_buffer: &'a mut InputBuffer,
    pub(crate) selection: &'a mut Selection,
    /// Previous transcript press, so a second one in quick succession is a
    /// double-click. `None` before the first press.
    pub(crate) transcript_last_click: &'a mut Option<TranscriptClick>,
    pub(crate) resize_cursors: &'a mut ResizeCursors,
    pub(crate) width: i32,
    pub(crate) height: i32,
    pub(crate) metrics: UiFontMetrics,
    pub(crate) mapped: bool,
    pub(crate) window_destroyed: bool,
    pub(crate) focused: &'a mut bool,
    pub(crate) presentation: &'a mut PresentationSettings,
    pub(crate) window_move_strategy: WindowMoveStrategy,
    pub(crate) window_move_telemetry: &'a mut WindowMoveTelemetry,
    pub(crate) window_session: &'a mut WindowSession,
    pub(crate) configure_events: u64,
    pub(crate) dirty: &'a mut bool,
    pub(crate) activity_dirty: &'a mut bool,
}

pub(crate) fn handle_button_press(event: &XEvent, context: PointerEventContext<'_>) {
    let button = unsafe { &*(event as *const XEvent).cast::<XButtonEvent>() };
    if button.button == 4 {
        let geometry = FrameGeometry::for_window(context.width, context.height, context.metrics);
        let over_encoder = geometry.rail.primary_encoder.contains(button.x, button.y);
        let over_attention = crate::render::oi::attention_page_contains(
            context.projection,
            button.x as f32,
            button.y as f32,
            geometry.oi_inner,
        );
        // Order matters: the attention rail lives *inside* the OI aperture,
        // so a broad `oi_inner` test placed before the rail test swallowed
        // every rail click and left the `over_attention` branch unreachable.
        // An approval could be paged only by the encoder, never by the rail it
        // is drawn in.
        // The encoder pages the attention rail; the rail itself pages it too,
        // because an approval is drawn in the rail and paged only from the
        // encoder was unreachable. Both call the same thing, so they are one
        // arm rather than two that happen to agree.
        let over_page =
            over_attention || (over_encoder && context.projection.attention_items.len() > 1);
        let changed = if over_page {
            crate::render::oi::cycle_attention_page(context.projection, -1)
        } else if over_encoder || geometry.oi_inner.contains(button.x, button.y) {
            context.projection.cycle_oi_history(-1)
        } else {
            false
        };
        // The wheel belongs to the conversation only when it is over the
        // operator display *and* a conversation is on screen. It previously
        // always drove transcript scrollback, so paging the attention rail or
        // the OI history on the right CRT also scrolled the left transcript -
        // two displays, one gesture, and the operator could not read history on
        // one side without losing their place on the other. It also previously
        // always drove terminal scrollback, which is empty during a
        // conversation, so scrolling a transcript did nothing at all. Fall
        // through to the terminal only once the transcript is at its limit.
        let over_conversation = !context.projection.conversation.is_empty()
            && geometry.operator_viewport.contains(button.x, button.y);
        let _scrolled = over_conversation
            && crate::render::transcript_scrollback::scroll_conversation(
                context.projection,
                SCROLL_LINES,
                geometry.operator_viewport.width - 40.0,
                geometry.operator_viewport.height,
                context.metrics.body,
            );
        // Scrolling stays owned by the surface under the pointer.
        //
        // The fall-through to terminal scrollback was conditioned on the
        // transcript *moving*, so a wheel gesture over the operator display did
        // nothing at all when the conversation was already at its limit - and
        // the gesture was handed to a terminal scrollback that is hidden
        // behind the transcript, moving content the operator cannot see. The
        // pointer was over a surface, the surface consumed the gesture, and the
        // display appeared frozen.
        //
        // Ownership is now by position: over the conversation the conversation
        // takes it, whether or not it had anywhere to go. Terminal scrollback
        // is reached only when the pointer is genuinely elsewhere.
        if !changed && !over_conversation {
            context.core.scroll_display(Scroll::Delta(3));
        }
        mark_dirty(context.dirty, context.activity_dirty);
    } else if button.button == 5 {
        let geometry = FrameGeometry::for_window(context.width, context.height, context.metrics);
        let over_encoder = geometry.rail.primary_encoder.contains(button.x, button.y);
        let over_attention = crate::render::oi::attention_page_contains(
            context.projection,
            button.x as f32,
            button.y as f32,
            geometry.oi_inner,
        );
        // Order matters: the attention rail lives *inside* the OI aperture,
        // so a broad `oi_inner` test placed before the rail test swallowed
        // every rail click and left the `over_attention` branch unreachable.
        // An approval could be paged only by the encoder, never by the rail it
        // is drawn in.
        // The encoder pages the attention rail; the rail itself pages it too,
        // because an approval is drawn in the rail and paged only from the
        // encoder was unreachable. Both call the same thing, so they are one
        // arm rather than two that happen to agree.
        let over_page =
            over_attention || (over_encoder && context.projection.attention_items.len() > 1);
        let changed = if over_page {
            crate::render::oi::cycle_attention_page(context.projection, 1)
        } else if over_encoder || geometry.oi_inner.contains(button.x, button.y) {
            context.projection.cycle_oi_history(1)
        } else {
            false
        };
        // Back towards the live tail, and only over the operator display.
        let over_conversation = !context.projection.conversation.is_empty()
            && geometry.operator_viewport.contains(button.x, button.y);
        let _scrolled = over_conversation
            && crate::render::transcript_scrollback::scroll_conversation(
                context.projection,
                -SCROLL_LINES,
                geometry.operator_viewport.width - 40.0,
                geometry.operator_viewport.height,
                context.metrics.body,
            );
        if !changed && !over_conversation {
            context.core.scroll_display(Scroll::Delta(-3));
        }
        mark_dirty(context.dirty, context.activity_dirty);
    } else if button.button == 2 {
        // Middle click is the conventional word-select gesture, and it is the
        // one a trackpad user reaches for. Without it the only way to select a
        // word was to drag across it exactly, which asks for precision the
        // transcript does not deserve.
        if !context.projection.conversation.is_empty() {
            let geometry =
                FrameGeometry::for_window(context.width, context.height, context.metrics);
            if geometry.operator_viewport.contains(button.x, button.y) {
                let (lines, row_height, cell_width) = transcript_hit_lines(&context, &geometry);
                let selected = crate::render::transcript_scrollback::select_word(
                    &mut context.projection.transcript_view.selection,
                    &lines,
                    button.x as f32,
                    button.y as f32,
                    row_height,
                    cell_width,
                );
                if selected {
                    *context.selection = None;
                    mark_dirty(context.dirty, context.activity_dirty);
                }
            }
        }
    } else if button.button == 1 {
        if context.mapped && !context.window_destroyed {
            set_input_focus_if_mapped(context.display, context.window, context.mapped);
        }
        *context.focused = true;
        if let Some(zone) = resize_zone(button.x, button.y, context.width, context.height) {
            *context.selection = None;
            context.resize_cursors.set(context.window, Some(zone));
            let drag = WindowDrag::new(
                context.display,
                context.window,
                button,
                context.width,
                context.height,
                WindowDragKind::Resize(zone),
            );
            if context.window_move_strategy.uses_ewmh() {
                context.window_move_telemetry.begin_ewmh();
                begin_window_resize(context.display, context.window, button, zone);
                context.window_session.pending_ewmh_gesture =
                    Some(PendingEwmhGesture::new(drag, context.configure_events));
            } else {
                context.window_session.window_drag = Some(drag);
                grab_window_pointer(context.display, context.window);
            }
        } else {
            let geometry =
                FrameGeometry::for_window(context.width, context.height, context.metrics);
            let attention_action = crate::render::oi::attention_hit_map(context.projection)
                .hit_physical(button.x as f32, button.y as f32, geometry.oi_inner)
                .cloned();
            if let Some(action) = attention_action {
                if write_attention_action(context.writer, &action) {
                    mark_dirty(context.dirty, context.activity_dirty);
                }
            } else if geometry.header.contains(button.x, button.y) {
                let drag = WindowDrag::new(
                    context.display,
                    context.window,
                    button,
                    context.width,
                    context.height,
                    WindowDragKind::Move,
                );
                if context.window_move_strategy.uses_ewmh() {
                    context.window_move_telemetry.begin_ewmh();
                    begin_window_move(context.display, context.window, button);
                    context.window_session.pending_ewmh_gesture =
                        Some(PendingEwmhGesture::new(drag, context.configure_events));
                } else {
                    context.window_session.window_drag = Some(drag);
                    grab_window_pointer(context.display, context.window);
                }
            } else if geometry.rail.primary_encoder.contains(button.x, button.y) {
                context.projection.return_to_live_oi();
                mark_dirty(context.dirty, context.activity_dirty);
            } else if let Some(control) =
                PresentationSettings::control_at(&geometry, button.x, button.y)
            {
                context.presentation.activate(control, button.x, &geometry);
                mark_dirty(context.dirty, context.activity_dirty);
            } else if geometry.prompt.contains(button.x, button.y) {
                let offset = ((button.x as f32 - geometry.prompt.x - geometry.prompt_padding_x)
                    / geometry.prompt_cell_width)
                    .max(0.0) as usize;
                context
                    .input_buffer
                    .set_cursor_chars(offset, button.state & SHIFT_MASK != 0);
                mark_dirty(context.dirty, context.activity_dirty);
            } else if !context.projection.conversation.is_empty()
                && geometry.operator_viewport.contains(button.x, button.y)
            {
                // The transcript occupies the operator viewport, so the
                // terminal's cell selection described text that was not on
                // screen. Select against the transcript's own layout.
                let (lines, row_height, cell_width) = transcript_hit_lines(&context, &geometry);
                // A second press in quick succession, in the same place, is a
                // double-click and selects the whole word. Every text surface
                // behaves this way, and without it the only way to select a word
                // is to drag across it exactly. Middle click already does this
                // for trackpads; a desktop mouse has no middle click.
                let now = Instant::now();
                let double = (*context.transcript_last_click).is_some_and(|last| {
                    now.duration_since(last.at) < DOUBLE_CLICK_WINDOW
                        && (last.x - button.x).abs() < DOUBLE_CLICK_SLOP
                        && (last.y - button.y).abs() < DOUBLE_CLICK_SLOP
                });
                *context.transcript_last_click = Some(TranscriptClick {
                    at: now,
                    x: button.x,
                    y: button.y,
                });
                let began = if double {
                    crate::render::transcript_scrollback::select_word(
                        &mut context.projection.transcript_view.selection,
                        &lines,
                        button.x as f32,
                        button.y as f32,
                        row_height,
                        cell_width,
                    )
                } else {
                    crate::render::transcript_scrollback::begin_selection(
                        &mut context.projection.transcript_view.selection,
                        &lines,
                        button.x as f32,
                        button.y as f32,
                        row_height,
                        cell_width,
                    )
                };
                if began {
                    *context.selection = None;
                    mark_dirty(context.dirty, context.activity_dirty);
                }
            } else if geometry.oi_inner.contains(button.x, button.y) {
                // A click on the OI that is not an attention action toggles
                // artifact expansion: the operator asks for more detail on the
                // primary surface, and Buddy yields. A second click collapses
                // it again. Presentation-only — the task state is untouched.
                context.projection.artifact_expanded = !context.projection.artifact_expanded;
                mark_dirty(context.dirty, context.activity_dirty);
            } else if let Some(cell) = geometry.cell_at(button.x, button.y) {
                *context.selection = Some((cell, cell));
                mark_dirty(context.dirty, context.activity_dirty);
            }
        }
    }
}

pub(crate) fn handle_motion(event: &XEvent, context: PointerEventContext<'_>) -> bool {
    let motion = unsafe { &*(event as *const XEvent).cast::<XMotionEvent>() };
    let zone = resize_zone(motion.x, motion.y, context.width, context.height);
    if motion.state & BUTTON1_MASK == 0 {
        context.resize_cursors.set(context.window, zone);
    }
    if let Some(pending) = context.window_session.pending_ewmh_gesture {
        if Instant::now() >= pending.deadline {
            context.window_session.pending_ewmh_gesture = None;
            context
                .window_move_telemetry
                .activate_fallback("ewmh_no_configure_before_grace");
            context.window_session.window_drag = Some(pending.drag);
            context.window_session.client_fallback_until =
                Some(Instant::now() + Duration::from_millis(500));
            grab_window_pointer(context.display, context.window);
        }
    }
    if let Some(drag) = context.window_session.window_drag {
        apply_window_drag(
            context.display,
            context.window,
            drag,
            motion.x_root,
            motion.y_root,
        );
        mark_dirty(context.dirty, context.activity_dirty);
        return true;
    }
    if motion.state & BUTTON1_MASK != 0 && zone.is_none() {
        let geometry = FrameGeometry::for_window(context.width, context.height, context.metrics);
        if let Some(control) = PresentationSettings::control_at(&geometry, motion.x, motion.y) {
            if matches!(
                control,
                crate::render::chassis::PresentationControl::Brightness
                    | crate::render::chassis::PresentationControl::Focus
            ) {
                context.presentation.activate(control, motion.x, &geometry);
                mark_dirty(context.dirty, context.activity_dirty);
            }
        } else if context.projection.transcript_view.selection.is_some() {
            let geometry =
                FrameGeometry::for_window(context.width, context.height, context.metrics);
            let (lines, row_height, cell_width) = transcript_hit_lines(&context, &geometry);
            let moved = crate::render::transcript_scrollback::extend_selection(
                &mut context.projection.transcript_view.selection,
                &lines,
                motion.x as f32,
                motion.y as f32,
                row_height,
                cell_width,
            );
            if moved {
                mark_dirty(context.dirty, context.activity_dirty);
            }
        } else if let (Some((anchor, _)), Some(cell)) =
            (*context.selection, geometry.cell_at(motion.x, motion.y))
        {
            *context.selection = Some((anchor, cell));
            mark_dirty(context.dirty, context.activity_dirty);
        }
    }
    false
}

pub(crate) fn handle_button_release(event: &XEvent, context: PointerEventContext<'_>) {
    let button = unsafe { &*(event as *const XEvent).cast::<XButtonEvent>() };
    if button.button != 1 {
        return;
    }
    if let Some(pending) = context.window_session.pending_ewmh_gesture.take() {
        context
            .window_move_telemetry
            .activate_fallback("ewmh_no_configure_before_release");
        apply_window_drag(
            context.display,
            context.window,
            pending.drag,
            button.x_root,
            button.y_root,
        );
    }
    let had_client_drag = context.window_session.window_drag.is_some();
    context.window_session.window_drag = None;
    context.window_session.client_fallback_until = None;
    if had_client_drag {
        unsafe { XUngrabPointer(context.display, CURRENT_TIME) };
    }
    if let (Some((anchor, _)), Some(cell)) = (
        *context.selection,
        FrameGeometry::for_window(context.width, context.height, context.metrics)
            .cell_at(button.x, button.y),
    ) {
        *context.selection = Some((anchor, cell));
        mark_dirty(context.dirty, context.activity_dirty);
    }
    context.resize_cursors.set(
        context.window,
        resize_zone(button.x, button.y, context.width, context.height),
    );
}

fn mark_dirty(dirty: &mut bool, activity_dirty: &mut bool) {
    *dirty = true;
    *activity_dirty = true;
}
