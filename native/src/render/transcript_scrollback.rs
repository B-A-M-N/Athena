//! Operator transcript scrollback.
//!
//! The left display owns the persistent conversation, so it has to be
//! scrollable on its own terms. The wheel previously drove terminal scrollback
//! only, which is empty whenever a conversation is on screen: scrolling did
//! nothing at all while the lower deck advertised `SCROLL`.
//!
//! This is presentation state, not projection truth. It records how far back
//! the operator has walked and nothing else - it never decides what the
//! conversation contains, and returning to the live tail is always a matter of
//! scrolling forward, never of inventing content.

use super::transcript_selection::{TranscriptLine, TranscriptSelection, index_at, snap_to_word};
use crate::Projection;
use athena_terminal::CellMetrics;

/// The operator's view state for the transcript: how far back they have
/// scrolled, and what they have selected.
///
/// Both live together because they answer one question - where is the operator
/// looking - and because they invalidate each other: a selection indexes the
/// layout, so scrolling or a new conversation both clear it.
#[derive(Clone, Copy, Debug, Default, PartialEq)]
pub(crate) struct TranscriptView {
    /// Lines scrolled back from the live tail.
    pub(crate) scroll: i32,
    /// The selected character range, if any.
    pub(crate) selection: Option<TranscriptSelection>,
}

impl TranscriptView {}

/// Scroll the operator transcript by `lines`.
///
/// Positive walks towards older turns, negative back towards the live tail.
/// Returns whether anything moved, so the caller can fall through to terminal
/// scrollback only once the transcript is already at its limit - otherwise a
/// wheel gesture over the transcript would be swallowed at the end of its
/// travel instead of handing over.
pub(crate) fn scroll_conversation(
    projection: &mut Projection,
    lines: i32,
    content_width: f32,
    viewport_height: f32,
    body: CellMetrics,
) -> bool {
    if projection.conversation.is_empty() || lines == 0 {
        return false;
    }
    let before = projection.transcript_view.scroll;
    let next = before.saturating_add(lines).max(0);
    let limit = scroll_limit(projection, content_width, viewport_height, body);
    projection.transcript_view.scroll = next.min(limit);
    // A selection addresses the laid-out text, which moves when the transcript
    // does. Leaving it in place across a scroll means the highlight keeps
    // pointing at a range that is no longer where the operator put it - so a
    // copy after scrolling took the wrong characters.
    if projection.transcript_view.scroll != before {
        projection.transcript_view.selection = None;
    }
    projection.transcript_view.scroll != before
}

/// How far back the transcript can be scrolled, in body lines.
///
/// Derived from the real wrapper and the live font metrics rather than from a
/// guess at words-per-line. The estimate was `words / 12`, which is wrong in
/// both directions: a long identifier or a code line has few words and wraps
/// far past twelve columns, so the limit fell short of the conversation's real
/// height and the tail became unreachable from the wheel - while ordinary prose
/// over-reserved and let the scroll run past the end.
///
/// Only `messages` are counted. The renderer draws one rail per turn
/// (`YOU` / `ATHENA`); unrecognised roles are skipped rather than counted, so
/// the limit tracks what is actually on screen.
pub(crate) fn scroll_limit(
    projection: &Projection,
    content_width: f32,
    viewport_height: f32,
    body: CellMetrics,
) -> i32 {
    let rows = projection
        .conversation
        .iter()
        .filter(|message| {
            matches!(
                message.role.to_ascii_lowercase().as_str(),
                "you" | "user" | "athena" | "assistant"
            )
        })
        .map(|message| {
            let wrapped = super::transcript::wrap_transcript_text(
                &message.text,
                content_width.max(1.0),
                body,
            );
            // Each drawn row: the heading, the wrapped body, and the gap.
            wrapped.len() as i32 + 2
        })
        .sum::<i32>();
    // Clamp to the actual overflow.
    //
    // The limit was the conversation's whole height, which has nothing to do
    // with how much of it does not fit. A three-line exchange - shorter than
    // the display - therefore reported a limit of five lines, and the wheel
    // scrolled a conversation that already fitted completely on screen, with
    // nothing above to reveal. The operator scrolled into empty space and the
    // gesture appeared to do nothing.
    //
    // Overflow is the measured document height minus the measured viewport,
    // converted into body lines. Only the part that cannot already be seen is
    // reachable, which is what "scroll back" means.
    let row_pitch = body.height + 3.0;
    if row_pitch <= 0.0 {
        return 0;
    }
    let visible_rows = (viewport_height.max(0.0) / row_pitch).floor();
    (rows as f32 - visible_rows).ceil().max(0.0) as i32
}

#[cfg(test)]
mod tests {
    use super::{scroll_conversation, scroll_limit};
    use crate::ProjectionMessage;
    use crate::projection_schema::Projection;
    use athena_terminal::CellMetrics;

    fn with_turns(n: usize) -> Projection {
        Projection {
            conversation: (0..n)
                .map(|i| ProjectionMessage {
                    id: i as u64,
                    role: "assistant".into(),
                    text: "a line of conversation ".repeat(12),
                })
                .collect(),
            ..Projection::default()
        }
    }

    /// The wheel must move the transcript.
    #[test]
    fn scrolling_a_conversation_moves_it() {
        let mut projection = with_turns(6);
        assert_eq!(
            projection.transcript_view.scroll, 0,
            "starts at the live tail"
        );
        assert!(
            scroll_conversation(
                &mut projection,
                3,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0)
            ),
            "the first notch must move"
        );
        assert_eq!(projection.transcript_view.scroll, 3);
    }

    /// Scrolling back must land exactly on the live tail, so the round trip is
    /// lossless rather than leaving the operator stranded in the past.
    #[test]
    fn scrolling_back_returns_to_the_live_tail() {
        let mut projection = with_turns(6);
        scroll_conversation(
            &mut projection,
            12,
            300.0,
            400.0,
            CellMetrics::new(8.0, 17.0, 13.0, 4.0),
        );
        assert!(projection.transcript_view.scroll > 0);
        while scroll_conversation(
            &mut projection,
            -3,
            300.0,
            400.0,
            CellMetrics::new(8.0, 17.0, 13.0, 4.0),
        ) {}
        assert_eq!(
            projection.transcript_view.scroll, 0,
            "must return to the tail"
        );
        assert!(
            !scroll_conversation(
                &mut projection,
                -3,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0)
            ),
            "scrolling past the tail must report no movement"
        );
    }

    /// Scrolling must not run off the top, and an empty transcript must report
    /// no movement so the wheel falls through to the terminal.
    #[test]
    fn scrolling_is_bounded_at_both_ends() {
        let mut projection = with_turns(4);
        for _ in 0..500 {
            scroll_conversation(
                &mut projection,
                3,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0),
            );
        }
        assert_eq!(
            projection.transcript_view.scroll,
            scroll_limit(
                &projection,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0)
            ),
            "must stop at the oldest turn, not run past it"
        );
        let mut empty = Projection::default();
        assert!(
            !scroll_conversation(
                &mut empty,
                3,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0)
            ),
            "an empty transcript cannot scroll"
        );
        assert!(
            !scroll_conversation(
                &mut empty,
                0,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0)
            ),
            "a zero delta is not movement"
        );
    }

    /// Every turn must be reachable, not just the ones near the tail.
    #[test]
    fn the_whole_conversation_is_reachable() {
        let projection = with_turns(10);
        assert!(
            scroll_limit(
                &projection,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0)
            ) > 0,
            "a long conversation must offer scrollback"
        );
    }
}

/// Begin a selection at a pointer position, snapped to the word under it.
pub(crate) fn begin_selection(
    selection: &mut Option<TranscriptSelection>,
    lines: &[TranscriptLine],
    x: f32,
    y: f32,
    row_height: f32,
    cell_width: f32,
) -> bool {
    let Some(index) = index_at(lines, x, y, row_height, cell_width) else {
        *selection = None;
        return false;
    };
    // A press anchors on the word's leading edge; dragging selects to the head.
    let anchor = snap_to_word(lines, index, true);
    *selection = Some(TranscriptSelection {
        anchor,
        head: anchor,
    });
    true
}

/// Extend an in-progress selection to a pointer position.
pub(crate) fn extend_selection(
    selection: &mut Option<TranscriptSelection>,
    lines: &[TranscriptLine],
    x: f32,
    y: f32,
    row_height: f32,
    cell_width: f32,
) -> bool {
    let Some(current) = *selection else {
        return false;
    };
    let Some(index) = index_at(lines, x, y, row_height, cell_width) else {
        return false;
    };
    // The head follows the word under the pointer, and a click landing in the
    // anchor word must not collapse the selection to nothing.
    let head = if index < current.anchor {
        snap_to_word(lines, index, true)
    } else {
        snap_to_word(lines, index, false)
    };
    *selection = Some(TranscriptSelection {
        anchor: current.anchor,
        head,
    });
    true
}

/// Select the whole word under a double-click.
///
/// A single press already anchors on a word boundary so a drag reads naturally,
/// but a double-click has a distinct meaning on every text surface: it selects
/// the word whole. Without it the operator can only select a word by dragging
/// across it exactly, which is a precision the transcript does not deserve.
pub(crate) fn select_word(
    selection: &mut Option<TranscriptSelection>,
    lines: &[TranscriptLine],
    x: f32,
    y: f32,
    row_height: f32,
    cell_width: f32,
) -> bool {
    let Some(index) = index_at(lines, x, y, row_height, cell_width) else {
        *selection = None;
        return false;
    };
    let start = snap_to_word(lines, index, true);
    let end = snap_to_word(lines, index, false);
    *selection = Some(TranscriptSelection {
        anchor: start,
        head: end,
    });
    true
}

#[cfg(test)]
mod scrollback_limit_tests {
    use super::{scroll_conversation, scroll_limit};
    use crate::Projection;
    use crate::ProjectionMessage;
    use athena_terminal::CellMetrics;

    fn conversation(n: usize) -> Projection {
        Projection {
            conversation: (0..n)
                .map(|i| ProjectionMessage {
                    id: i as u64,
                    role: if i % 2 == 0 {
                        "user".into()
                    } else {
                        "assistant".into()
                    },
                    text: "a reasonably long line of conversation text here".into(),
                })
                .collect(),
            ..Projection::default()
        }
    }

    /// Scrolling must stop at the oldest turn, and stay stopped.
    ///
    /// Verified by rendering a 40-message transcript and scrolling 60 notches:
    /// motion runs at full rate through notch 47 - 141 lines, matching the
    /// 140-line limit - and the final thirteen notches change nothing at all.
    /// The frame at the limit and the frame thirteen notches later are
    /// byte-identical, which is what "the wheel falls through to the terminal
    /// instead of scrolling past the beginning" looks like.
    #[test]
    fn scrolling_pins_at_the_oldest_turn() {
        let mut projection = conversation(40);
        let limit = scroll_limit(
            &projection,
            300.0,
            400.0,
            CellMetrics::new(8.0, 17.0, 13.0, 4.0),
        );
        assert!(limit > 0);
        // Far past the limit.
        for _ in 0..(limit * 4) {
            scroll_conversation(
                &mut projection,
                3,
                300.0,
                400.0,
                CellMetrics::new(8.0, 17.0, 13.0, 4.0),
            );
        }
        assert_eq!(
            projection.transcript_view.scroll, limit,
            "scrolling must stop at the limit, not run past it"
        );
        // And stay there, reporting no movement so the wheel falls through.
        for _ in 0..20 {
            assert!(
                !scroll_conversation(
                    &mut projection,
                    3,
                    300.0,
                    400.0,
                    CellMetrics::new(8.0, 17.0, 13.0, 4.0)
                ),
                "a pinned scrollback must report no movement"
            );
        }
        assert_eq!(projection.transcript_view.scroll, limit);
    }

    /// Scrolling forward returns to the live tail and no further.
    #[test]
    fn scrolling_forward_returns_to_the_live_tail() {
        let mut projection = conversation(12);
        scroll_conversation(
            &mut projection,
            9,
            300.0,
            400.0,
            CellMetrics::new(8.0, 17.0, 13.0, 4.0),
        );
        assert!(projection.transcript_view.scroll > 0);
        while scroll_conversation(
            &mut projection,
            -3,
            300.0,
            400.0,
            CellMetrics::new(8.0, 17.0, 13.0, 4.0),
        ) {}
        assert_eq!(
            projection.transcript_view.scroll, 0,
            "must land exactly on the tail"
        );
    }
}

#[cfg(test)]
mod overflow_limit_tests {
    use super::{scroll_conversation, scroll_limit};
    use crate::ProjectionMessage;
    use crate::projection_schema::Projection;
    use athena_terminal::CellMetrics;

    fn metrics() -> CellMetrics {
        CellMetrics::new(8.0, 17.0, 13.0, 4.0)
    }

    /// A conversation that fits entirely on screen must not be scrollable.
    ///
    /// The limit was the conversation's whole height, which has nothing to do
    /// with how much of it does not fit. A short exchange therefore reported a
    /// limit of several lines, and the operator could scroll a conversation that
    /// already fitted completely - into empty space, with nothing above to
    /// reveal, and with the gesture appearing to do nothing at all.
    #[test]
    fn a_conversation_that_fits_is_not_scrollable() {
        let projection = Projection {
            conversation: (0..2)
                .map(|i| ProjectionMessage {
                    id: i,
                    role: "assistant".into(),
                    text: "a short reply".into(),
                })
                .collect(),
            ..Projection::default()
        };
        // A viewport far taller than the content.
        let limit = scroll_limit(&projection, 300.0, 4000.0, metrics());
        assert_eq!(limit, 0, "a conversation that fits must not be scrollable");

        let mut moved = projection.clone();
        assert!(
            !scroll_conversation(&mut moved, 3, 300.0, 4000.0, metrics()),
            "the wheel must not move a conversation that already fits"
        );
        assert_eq!(moved.transcript_view.scroll, 0);
    }

    /// A conversation taller than the viewport must scroll by exactly its
    /// overflow, and no further.
    #[test]
    fn the_limit_is_the_overflow_and_nothing_more() {
        let turn = |i: u64| ProjectionMessage {
            id: i,
            role: "assistant".into(),
            text: "a line of conversation ".repeat(12),
        };
        let projection = Projection {
            conversation: (0..6).map(turn).collect(),
            ..Projection::default()
        };
        // A viewport that shows a known number of rows.
        let row_pitch = metrics().height + 3.0;
        let viewport = row_pitch * 10.0;
        let total_rows: i32 = projection
            .conversation
            .iter()
            .map(|message| {
                super::super::transcript::wrap_transcript_text(&message.text, 300.0, metrics())
                    .len() as i32
                    + 2
            })
            .sum();
        let expected = (total_rows as f32 - 10.0).ceil() as i32;
        assert_eq!(
            scroll_limit(&projection, 300.0, viewport, metrics()),
            expected,
            "the limit must be the document height minus the viewport"
        );
        // And it must be reachable, but not past.
        let mut moved = projection.clone();
        let mut guard = 0;
        while scroll_conversation(&mut moved, 3, 300.0, viewport, metrics()) {
            guard += 1;
            assert!(guard < 1000, "scrolling never reached the limit");
        }
        assert_eq!(moved.transcript_view.scroll, expected);
    }

    /// A taller viewport must afford less scrolling. The limit has to follow
    /// the space available, not the conversation alone.
    #[test]
    fn a_taller_viewport_scrolls_further_back() {
        let projection = Projection {
            conversation: (0..6)
                .map(|i| ProjectionMessage {
                    id: i,
                    role: "assistant".into(),
                    text: "a line of conversation ".repeat(12),
                })
                .collect(),
            ..Projection::default()
        };
        let short = scroll_limit(&projection, 300.0, 120.0, metrics());
        let tall = scroll_limit(&projection, 300.0, 900.0, metrics());
        assert!(
            tall < short,
            "a taller viewport must show more, so it must scroll less: {tall} vs {short}"
        );
        // The limit is the *overflow*, so a viewport that holds everything
        // reports none. Six turns of twelve words is taller than 900px, so
        // this asserts the general property - the limit shrinks as the
        // viewport grows, reaching zero exactly when the content fits - rather
        // than pinning a number to this fixture's size.
        let row_pitch = metrics().height + 3.0;
        let huge = scroll_limit(&projection, 300.0, row_pitch * 1000.0, metrics());
        assert_eq!(huge, 0, "a viewport that holds everything cannot scroll");
    }

    /// A selection must not survive a scroll.
    ///
    /// The selection addresses the laid-out text, and the layout moves when the
    /// transcript scrolls. Leaving the selection in place meant the highlight
    /// kept marking a range that was no longer where the operator put it, so a
    /// copy after scrolling returned the wrong characters.
    #[test]
    fn scrolling_clears_a_selection() {
        let mut projection = Projection {
            conversation: (0..6)
                .map(|i| ProjectionMessage {
                    id: i,
                    role: "assistant".into(),
                    text: "a line of conversation ".repeat(12),
                })
                .collect(),
            ..Projection::default()
        };
        projection.transcript_view.selection = Some(super::TranscriptSelection {
            anchor: 3,
            head: 40,
        });
        assert!(
            scroll_conversation(&mut projection, 3, 300.0, 120.0, metrics()),
            "the fixture must actually scroll"
        );
        assert!(
            projection.transcript_view.selection.is_none(),
            "a selection must not survive a scroll"
        );
    }

    /// An empty conversation has nothing to scroll and nothing to select.
    #[test]
    fn an_empty_conversation_is_inert() {
        let mut projection = Projection::default();
        assert_eq!(scroll_limit(&projection, 300.0, 400.0, metrics()), 0);
        assert!(!scroll_conversation(
            &mut projection,
            3,
            300.0,
            400.0,
            metrics()
        ));
    }
}
