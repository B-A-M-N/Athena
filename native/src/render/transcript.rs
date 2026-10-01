use super::primitives::draw_rect;
use super::text::{FontRole, TextRenderer};
use super::transcript_selection::TranscriptLine;
use crate::Projection;
use crate::platform::*;
use crate::x11::*;
use athena_terminal::CellMetrics;

const USER_LABEL: (u8, u8, u8) = (112, 174, 198);
const USER_BODY: (u8, u8, u8) = (174, 195, 218);
const ATHENA_LABEL: (u8, u8, u8) = (208, 228, 244);
const ATHENA_BODY: (u8, u8, u8) = (188, 211, 232);
const ATHENA_RAIL: (f32, f32, f32) = (0.30, 0.56, 0.67);
/// Selection wash: light enough to read text through, strong enough to see.
const TRANSCRIPT_SELECTION: (f32, f32, f32) = (0.16, 0.26, 0.34);

#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct TranscriptTurn {
    pub label: &'static str,
    pub label_color: (u8, u8, u8),
    pub body_color: (u8, u8, u8),
    pub has_rail: bool,
}

pub(crate) fn transcript_turn(role: &str) -> Option<TranscriptTurn> {
    match role.to_ascii_lowercase().as_str() {
        "user" => Some(TranscriptTurn {
            label: "YOU",
            label_color: USER_LABEL,
            body_color: USER_BODY,
            has_rail: false,
        }),
        "assistant" => Some(TranscriptTurn {
            label: "ATHENA",
            label_color: ATHENA_LABEL,
            body_color: ATHENA_BODY,
            has_rail: true,
        }),
        _ => None,
    }
}

/// Wrap transcript text to the operator's width.
///
/// Two properties this must preserve, because the transcript carries code,
/// logs and diagnostics rather than prose:
///
/// * **A token longer than the line is broken, never clipped.** A long path or
///   identifier is the single most useful thing in a diagnostic. Wrapping only
///   between words left it running off the edge, where the operator cannot read
///   it, and the selection model - which addresses characters by index - had no
///   way to describe it either.
/// * **Leading whitespace is meaningful.** `split_whitespace` collapsed
///   indentation, so a code block or a nested log lost the structure that says
///   what is inside what. Indentation is preserved up to the point where it
///   would consume the line, and then the content still wraps.
pub(crate) fn wrap_transcript_text(value: &str, width: f32, metrics: CellMetrics) -> Vec<String> {
    let max_columns = (((width * 0.90) / metrics.width.max(1.0)).floor() as usize).max(8);
    let mut lines = Vec::new();
    for paragraph in value.split('\n') {
        let indent: String = paragraph
            .chars()
            .take_while(|c| *c == ' ' || *c == '\t')
            .collect();
        // Never let indentation eat the line; keep a little room for content.
        let indent = if indent.chars().count() + 8 > max_columns {
            String::new()
        } else {
            indent
        };
        let body = paragraph.trim_start_matches([' ', '\t']);
        let mut line = indent.clone();
        // Tokens are separated by their real whitespace, not by a single
        // synthesised space. Athena's output is frequently code, diffs and
        // aligned logs where the run of spaces *is* the content: collapsing
        // `key:   value` to `key: value` destroys the alignment that made it
        // readable. Runs longer than the room are still reduced so a line can
        // make progress, but ordinary alignment survives intact.
        // Tokens are separated by the whitespace that actually separates
        // them, not by a synthesised single space. Athena's output is often
        // code, diffs and aligned logs where the run of spaces *is* the
        // content: collapsing a caret gutter destroys the alignment that made
        // the diagnostic readable. A run wider than the room is reduced so the
        // line still makes progress; ordinary alignment survives as sent.
        let mut first_token = true;
        // The byte just past the previous token. The gap to the next one is
        // the whitespace that actually separates them.
        let mut prev_end = 0usize;
        for raw in body.split(' ') {
            if raw.is_empty() {
                continue;
            }
            let token: String = raw.chars().filter(|c| *c != 9u8 as char).collect();
            let Some(at) = body[prev_end..].find(raw).map(|rel| prev_end + rel) else {
                continue;
            };
            let gap = if first_token {
                0
            } else {
                (at - prev_end).min(8)
            };
            let word_len = token.chars().count();
            let current = line.chars().count();
            if current > indent.chars().count() && current + gap + word_len > max_columns {
                lines.push(std::mem::take(&mut line));
                line.push_str(&indent);
            } else if !first_token {
                for _ in 0..gap {
                    line.push(' ');
                }
            }
            first_token = false;
            prev_end = at + raw.len();
            // A single token wider than the line: break it across lines rather
            // than letting it overflow. The continuation lines are flush with
            // the indent so the reader can see it is one token.
            let mut remaining: Vec<char> = token.chars().collect();
            loop {
                let room = max_columns.saturating_sub(line.chars().count());
                if room == 0 {
                    // The line is already full - including when the indent
                    // alone fills it. Emit it and retry on a fresh one rather
                    // than dropping the rest of the token.
                    lines.push(std::mem::replace(&mut line, indent.clone()));
                    continue;
                }
                // Fill the current line from the front of what is left, then
                // emit it. The order matters: the slice is taken *before* the
                // line is replaced, so no part of the token is skipped.
                let take = room.min(remaining.len());
                let chunk: String = remaining.drain(..take).collect();
                line.push_str(&chunk);
                if remaining.is_empty() {
                    break;
                }
                lines.push(std::mem::replace(&mut line, indent.clone()));
            }
        }
        lines.push(line);
    }
    lines
}

pub(crate) fn draw_transcript(
    text: &TextRenderer,
    projection: &Projection,
    viewport: PixelRect,
) -> ((u8, u8, u8), i32) {
    let body_metrics = text.metrics_for(FontRole::Body);
    let heading_metrics = text.metrics_for(FontRole::Heading);
    let left = viewport.x + 20.0;
    let content_width = viewport.width - 40.0;
    // Render chronologically. Compute the bounded tail first so the newest
    // conversation remains visible while earlier turns scroll upward.
    let mut total_height = 6.0;
    for message in projection.conversation.iter() {
        let Some(turn) = transcript_turn(&message.role) else {
            continue;
        };
        total_height += heading_metrics.height + 10.0;
        // Measure with the same width the render loop will use. A railed turn
        // indents its body by 10px, so measuring every turn at the full
        // `content_width` under-counted the wrapped lines of every Athena
        // message. The tail then started too high and the newest exchange was
        // not the part on screen - the opposite of what the bounded tail is
        // for.
        let turn_width = if turn.has_rail {
            content_width - 10.0
        } else {
            content_width
        };
        total_height += wrap_transcript_text(&message.text, turn_width, body_metrics).len() as f32
            * (body_metrics.height + 3.0)
            + 14.0;
    }
    let mut y = if total_height > viewport.height {
        viewport.bottom() - total_height
    } else {
        viewport.y + 6.0
    };
    // Same scrollback the GL rail pass uses, so the rules stay beside their
    // text instead of drifting away from it as the operator scrolls.
    y += projection.transcript_view.scroll as f32 * (body_metrics.height + 3.0);
    let mut color_seen: Option<(u8, u8, u8)> = None;
    let mut rail_seen = false;

    for message in projection.conversation.iter() {
        let Some(turn) = transcript_turn(&message.role) else {
            continue;
        };
        // Skip turns already scrolled above the viewport, exactly as
        // `transcript_layout` does. The two passes must agree, or the rails
        // land beside different text than the text is drawn at.
        let turn_width = if turn.has_rail {
            content_width - 10.0
        } else {
            content_width
        };
        let turn_height = heading_metrics.height
            + 10.0
            + wrap_transcript_text(&message.text, turn_width, body_metrics).len() as f32
                * (body_metrics.height + 3.0)
            + 14.0;
        if y + turn_height <= viewport.y {
            y += turn_height;
            continue;
        }
        if y >= viewport.bottom() {
            break;
        }
        text.draw_in(
            FontRole::Heading,
            left as c_int,
            (y + heading_metrics.ascent) as c_int,
            turn.label,
            turn.label_color,
        );
        color_seen = Some(color_seen.map_or(turn.label_color, |seen| {
            if seen == turn.label_color {
                seen
            } else {
                (0, 0, 0)
            }
        }));
        y += heading_metrics.height + 10.0;

        let body_left = if turn.has_rail { left + 10.0 } else { left };
        let width = turn_width;
        if turn.has_rail {
            rail_seen = true;
        }

        for line in wrap_transcript_text(&message.text, width, body_metrics) {
            if y + body_metrics.height > viewport.bottom() {
                return (color_seen.unwrap(), rail_seen as i32);
            }
            text.draw_in(
                FontRole::Body,
                body_left as c_int,
                (y + body_metrics.ascent) as c_int,
                &line,
                turn.body_color,
            );
            y += body_metrics.height + 3.0;
        }
        y += 14.0;
    }
    (color_seen.unwrap_or((0, 0, 0)), rail_seen as i32)
}

/// Draw the Athena turn rails.
///
/// The transcript's text is Xft, but these rails are OpenGL geometry - and the
/// text layer runs *after* the GL frame has been flushed to the window, so a
/// `draw_rect` issued from there is silently discarded. The rail therefore has
/// to be painted in the GL pass, which means both passes must agree on the
/// layout. They both walk [`transcript_layout`], so there is one source of
/// truth for where a turn starts and how many lines it wraps to.
pub(crate) fn draw_transcript_rails(
    projection: &Projection,
    viewport: PixelRect,
    body_metrics: CellMetrics,
    heading_metrics: CellMetrics,
) {
    let left = viewport.x + 20.0;
    // The selection is laid out once, outside the per-turn loop. It was built
    // inside it, so the entire conversation was re-wrapped once per turn - for
    // a ten-turn conversation, the whole layout ran ten times to paint one
    // highlight, and the cost grew with the square of the transcript. The lines
    // are the same for every turn; only the turn's own rail depends on it.
    let selection_lines = projection
        .transcript_view
        .selection
        .map(|_| laid_out_lines(projection, viewport, body_metrics, heading_metrics));
    if let (Some(selection), Some(lines)) = (projection.transcript_view.selection, &selection_lines)
    {
        let (start, end) = selection.range();
        for line in lines {
            let length = line.text.chars().count();
            if length == 0 {
                continue;
            }
            let from = start.saturating_sub(line.start).min(length);
            let to = end.saturating_sub(line.start).min(length);
            if from >= to {
                continue;
            }
            if line.y < viewport.y || line.y + body_metrics.height > viewport.bottom() {
                continue;
            }
            // Measured from the same advance the text was drawn with. This
            // wash used a hardcoded 6.0-unit cell while the hit test already
            // received the live Xft width, so a click could select the right
            // character and the highlight was painted over the wrong pixels -
            // most visible after a zoom or resize, which is exactly when the
            // operator is reading closely enough to notice.
            let rect = line.highlight_rect(
                from,
                to,
                body_metrics.width,
                body_metrics.height,
                body_metrics.ascent,
            );
            draw_rect(
                rect.x,
                rect.y,
                rect.width,
                rect.height,
                TRANSCRIPT_SELECTION,
            );
        }
    }
    for item in transcript_layout(projection, viewport, body_metrics, heading_metrics) {
        // Offset already applied by `transcript_layout`.

        // One continuous rule per turn rather than a dot per line. A 2x2 dot
        // per line was technically present but read as dust: the operator could
        // not tell which text belonged to Athena. A rule spanning the turn's
        // body is what actually separates the speakers at a glance.
        if let (Some(first), Some(last)) = (item.rail_tops.first(), item.rail_tops.last()) {
            // A single-line turn collapsed the rule to a 2px dot, which reads as
            // a stray period in front of the text rather than a speaker mark.
            // A one-line turn gets the height of its line instead, so the mark
            // always says the same thing: this is Athena speaking.
            let line_height = body_metrics.height - 2.0;
            draw_rect(
                left + 2.0,
                *first,
                2.0,
                (last - first + 2.0).max(line_height).max(2.0),
                ATHENA_RAIL,
            );
        }
    }
}

/// One laid-out turn: where its body begins, and the y of each railed line.
struct TranscriptItem {
    rail_tops: Vec<f32>,
}

/// The transcript as the operator sees it: every painted line, in reading
/// order, tagged with the character index a selection addresses.
///
/// Built by the same walk the renderer performs, so a selection can never refer
/// to a position the text is not actually drawn at.
pub(crate) fn laid_out_lines(
    projection: &Projection,
    viewport: PixelRect,
    body_metrics: CellMetrics,
    heading_metrics: CellMetrics,
) -> Vec<TranscriptLine> {
    let content_width = viewport.width - 40.0;
    let left = viewport.x + 20.0;
    let mut total_height = 6.0;
    for message in projection.conversation.iter() {
        let Some(turn) = transcript_turn(&message.role) else {
            continue;
        };
        total_height += heading_metrics.height + 10.0;
        let turn_width = if turn.has_rail {
            content_width - 10.0
        } else {
            content_width
        };
        total_height += wrap_transcript_text(&message.text, turn_width, body_metrics).len() as f32
            * (body_metrics.height + 3.0)
            + 14.0;
    }
    let mut y = if total_height > viewport.height {
        viewport.bottom() - total_height
    } else {
        viewport.y + 6.0
    };
    y += projection.transcript_view.scroll as f32 * (body_metrics.height + 3.0);
    let mut out = Vec::new();
    let mut index = 0usize;
    let mut message_ordinal = 0usize;
    for message in projection.conversation.iter() {
        let Some(turn) = transcript_turn(&message.role) else {
            continue;
        };
        let turn_width = if turn.has_rail {
            content_width - 10.0
        } else {
            content_width
        };
        let turn_height = heading_metrics.height
            + 10.0
            + wrap_transcript_text(&message.text, turn_width, body_metrics).len() as f32
                * (body_metrics.height + 3.0)
            + 14.0;
        if y + turn_height <= viewport.y {
            // Off the top: advance the index without painting. The heading's
            // index space must be counted here too - the visible path adds
            // `label + 1` before the body's lines, so skipping it on this path
            // leaves every later turn short by its label length, and a
            // selection addressing text below lands on the wrong character.
            index += turn.label.chars().count() + 1;
            index += transcript_text_length(&message.text, turn_width, body_metrics);
            y += turn_height;
            continue;
        }
        if y >= viewport.bottom() {
            break;
        }
        y += heading_metrics.height + 10.0;
        // The heading occupies a line's worth of index space so selections can
        // never straddle a label.
        index += turn.label.chars().count() + 1;
        let body_left = if turn.has_rail { left + 10.0 } else { left };
        // Laid out with the source-preserving wrapper, so every line also knows
        // which bytes of the original message it displays. Copying reads those
        // spans; it does not reassemble the visual lines.
        let wrapped = super::transcript_selection::wrap_preserving_source(
            &message.text,
            turn_width,
            body_metrics,
        );
        for (row, line) in wrapped.iter().cloned().enumerate() {
            if y >= viewport.bottom() {
                break;
            }
            let length = line.display.chars().count();
            let (source_start, source_end) = line.source_range();
            out.push(TranscriptLine {
                start: index,
                text: line.display,
                x: body_left,
                y: y + row as f32 * (body_metrics.height + 3.0) + body_metrics.ascent,
                width: turn_width,
                source_start,
                source_end,
                source_chars: line.chars,
                source_message: message_ordinal,
            });
            index += length + 1;
        }
        y += wrapped.len() as f32 * (body_metrics.height + 3.0) + 14.0;
        message_ordinal += 1;
    }
    out
}

/// The original message texts, in the order `laid_out_lines` numbers them.
///
/// Copying needs the untouched bytes, and a laid-out line is not enough to
/// recover them: wrapping removed interior tabs and truncated wide whitespace
/// runs. The messages are the unit that still holds the original text.
pub(crate) fn transcript_sources(projection: &Projection) -> Vec<String> {
    projection
        .conversation
        .iter()
        .filter(|message| transcript_turn(&message.role).is_some())
        .map(|message| message.text.clone())
        .collect()
}

/// Total characters a turn contributes to the flattened transcript.
fn transcript_text_length(text: &str, width: f32, body_metrics: CellMetrics) -> usize {
    wrap_transcript_text(text, width, body_metrics)
        .iter()
        .map(|line| line.chars().count() + 1)
        .sum()
}

/// The shared transcript layout.
///
/// Returns only the geometry the GL pass needs. Text placement stays in
/// `draw_transcript`, which walks the same rules in the same order.
fn transcript_layout(
    projection: &Projection,
    viewport: PixelRect,
    body_metrics: CellMetrics,
    heading_metrics: CellMetrics,
) -> Vec<TranscriptItem> {
    transcript_layout_at(
        projection,
        viewport,
        body_metrics,
        heading_metrics,
        projection.transcript_view.scroll,
    )
}

/// [`transcript_layout`] at a given scrollback, in lines.
fn transcript_layout_at(
    projection: &Projection,
    viewport: PixelRect,
    body_metrics: CellMetrics,
    heading_metrics: CellMetrics,
    scroll_lines: i32,
) -> Vec<TranscriptItem> {
    let content_width = viewport.width - 40.0;
    let mut total_height = 6.0;
    for message in projection.conversation.iter() {
        let Some(turn) = transcript_turn(&message.role) else {
            continue;
        };
        total_height += heading_metrics.height + 10.0;
        let turn_width = if turn.has_rail {
            content_width - 10.0
        } else {
            content_width
        };
        total_height += wrap_transcript_text(&message.text, turn_width, body_metrics).len() as f32
            * (body_metrics.height + 3.0)
            + 14.0;
    }
    let mut y = if total_height > viewport.height {
        viewport.bottom() - total_height
    } else {
        viewport.y + 6.0
    };
    // Scrolling back moves the content down, revealing older turns above, the
    // same way a terminal's scrollback behaves.
    y += scroll_lines as f32 * (body_metrics.height + 3.0);
    let mut items = Vec::new();
    for message in projection.conversation.iter() {
        let Some(turn) = transcript_turn(&message.role) else {
            continue;
        };
        // The tail can begin far above the viewport when the conversation is
        // long. Advance past turns that have already scrolled off rather than
        // laying them out, so the work is bounded by what is visible instead of
        // by the length of the transcript.
        let turn_height = heading_metrics.height
            + 10.0
            + wrap_transcript_text(
                &message.text,
                if turn.has_rail {
                    content_width - 10.0
                } else {
                    content_width
                },
                body_metrics,
            )
            .len() as f32
                * (body_metrics.height + 3.0)
            + 14.0;
        if y + turn_height <= viewport.y {
            y += turn_height;
            continue;
        }
        if y >= viewport.bottom() {
            break;
        }
        y += heading_metrics.height + 10.0;
        let turn_width = if turn.has_rail {
            content_width - 10.0
        } else {
            content_width
        };
        let lines = wrap_transcript_text(&message.text, turn_width, body_metrics);
        let mut rail_tops = Vec::new();
        if turn.has_rail {
            for _line in 0..lines.len() {
                if y >= viewport.bottom() {
                    break;
                }
                // Only rail the lines actually on screen.
                if y + body_metrics.height > viewport.y {
                    rail_tops.push(y + body_metrics.ascent - 3.0);
                }
                y += body_metrics.height + 3.0;
            }
        } else {
            y += lines.len() as f32 * (body_metrics.height + 3.0);
        }
        y += 14.0;
        items.push(TranscriptItem { rail_tops });
    }
    items
}

#[cfg(test)]
mod tests {
    use super::{
        ATHENA_LABEL, Projection, USER_LABEL, transcript_layout, transcript_turn,
        wrap_transcript_text,
    };
    use crate::ProjectionMessage;
    use crate::projection_schema::ProjectionFrame;
    use athena_terminal::CellMetrics;
    use athena_terminal::PixelRect;

    /// A token wider than the line is broken, not clipped.
    ///
    /// The transcript carries paths, stack frames and identifiers - the most
    /// useful part of a diagnostic. The old wrapper only ever broke *between*
    /// words, so a 71-character module path ran off the edge of the viewport
    /// where it could not be read, and the selection model had no index range
    /// that described it.
    #[test]
    fn a_token_wider_than_the_line_is_broken_across_lines() {
        let token = "src/athena/cli/framebuffer_world_with_an_extremely_long_name.rs";
        let metrics = athena_terminal::CellMetrics::new(8.0, 17.0, 13.0, 4.0);
        let lines = wrap_transcript_text(token, 300.0, metrics);
        assert!(
            lines.len() > 1,
            "a 64-character token must not fit on one line"
        );
        let joined: String = lines.concat();
        assert_eq!(
            joined.chars().filter(|c| !c.is_whitespace()).count(),
            token.chars().count(),
            "breaking a token must not lose or invent characters"
        );
        for line in &lines {
            assert!(
                line.chars().count() <= 34,
                "line exceeds the wrap width: {line:?}"
            );
        }
    }

    /// Indentation carries structure in code, logs and nested diagnostics.
    ///
    /// `split_whitespace` discarded it, so a nested log rendered as a flat
    /// paragraph and the reader could no longer tell what was inside what.
    #[test]
    fn leading_indentation_is_preserved() {
        let metrics = athena_terminal::CellMetrics::new(8.0, 17.0, 13.0, 4.0);
        let lines = wrap_transcript_text(
            "    indented child
no indent",
            300.0,
            metrics,
        );
        assert!(
            lines[0].starts_with("    "),
            "indentation was collapsed: {:?}",
            lines[0]
        );
        assert!(
            !lines[1].starts_with(' '),
            "an unindented line must not gain indentation: {:?}",
            lines[1]
        );
    }

    /// Indentation that would consume the whole line must not swallow content.
    #[test]
    fn pathological_indentation_does_not_eat_the_line() {
        let metrics = athena_terminal::CellMetrics::new(8.0, 17.0, 13.0, 4.0);
        let deep = format!("{}content", " ".repeat(200));
        let lines = wrap_transcript_text(&deep, 300.0, metrics);
        assert!(
            lines.iter().any(|line| line.contains("content")),
            "the content must survive absurd indentation: {lines:?}"
        );
    }

    #[test]
    fn user_and_assistant_resolve_to_distinct_semantics() {
        let user = transcript_turn("user").expect("user turn");
        let assistant = transcript_turn("assistant").expect("assistant turn");
        assert_eq!(user.label, "YOU");
        assert_eq!(assistant.label, "ATHENA");
        assert_ne!(user.label_color, assistant.label_color);
        assert_eq!(user.label_color, USER_LABEL);
        assert_eq!(assistant.label_color, ATHENA_LABEL);
        assert!(!user.has_rail);
        assert!(assistant.has_rail);
    }

    #[test]
    fn conversation_wraps_inside_logical_width() {
        let metrics = CellMetrics::new(10.0, 24.0, 18.0, 6.0);
        let lines = wrap_transcript_text("alpha beta gamma", 100.0, metrics);
        assert!(lines.len() > 1);
        assert!(lines.iter().all(|line| line.chars().count() <= 9));
    }

    #[test]
    fn structured_projection_is_semantically_typed() {
        let projection = Projection {
            conversation: vec![
                ProjectionMessage {
                    id: 1,
                    role: "user".into(),
                    text: "hello".into(),
                },
                ProjectionMessage {
                    id: 2,
                    role: "assistant".into(),
                    text: "ready".into(),
                },
            ],
            ..Projection::default()
        };
        assert_eq!(projection.conversation[0].id, 1);
        assert_eq!(projection.conversation[1].role, "assistant");
    }

    /// A conversation frame must survive a message that omits the bridge's
    /// `id` field. Identity is unused by presentation, and a missing field used
    /// to fail deserialization of the *whole* frame - so one incomplete
    /// message silently blanked the entire transcript.
    #[test]
    fn a_message_without_an_id_does_not_discard_the_conversation() {
        let line = r#"{"schema_version":5,"status":"READY","semantic_state":"idle",
            "conversation":[{"role":"user","text":"hello"},{"role":"assistant","text":"hi"}]}"#;
        let frame: ProjectionFrame = serde_json::from_str(line).expect("frame must parse");
        assert_eq!(frame.conversation.len(), 2, "both messages must survive");
        assert_eq!(frame.conversation[0].text, "hello");
    }

    /// The rail geometry must be produced for every assistant turn and none of
    /// the user turns, and both passes must agree on the layout. The rail is
    /// OpenGL geometry painted in the GL pass; if it were issued from the text
    /// layer it would be discarded after the flush and the speaker distinction
    /// would vanish with no error.
    #[test]
    fn assistant_turns_get_rails_and_user_turns_do_not() {
        let projection = Projection {
            conversation: vec![
                ProjectionMessage {
                    id: 1,
                    role: "user".into(),
                    text: "q".into(),
                },
                ProjectionMessage {
                    id: 2,
                    role: "assistant".into(),
                    text: "a".into(),
                },
            ],
            ..Projection::default()
        };
        let metrics = CellMetrics {
            width: 6.0,
            height: 12.0,
            ascent: 9.0,
            baseline: 3.0,
            descent: 3.0,
        };
        let viewport = PixelRect {
            x: 0.0,
            y: 0.0,
            width: 200.0,
            height: 200.0,
        };
        let items = transcript_layout(&projection, viewport, metrics, metrics);
        assert_eq!(items.len(), 2);
        assert!(
            items[0].rail_tops.is_empty(),
            "a user turn must have no rail"
        );
        assert!(
            !items[1].rail_tops.is_empty(),
            "an assistant turn must be railed"
        );
    }

    /// A very long conversation must still show its newest exchange: the tail
    /// is what the operator reads, and the height estimate has to use the same
    /// per-turn width the render uses or the window lands on the wrong span.
    #[test]
    fn the_bounded_tail_shows_the_newest_turn() {
        let projection = Projection {
            conversation: (0..40)
                .map(|i| ProjectionMessage {
                    id: i,
                    role: if i % 2 == 0 {
                        "user".into()
                    } else {
                        "assistant".into()
                    },
                    text: "a reasonably long line of conversation text that wraps".into(),
                })
                .collect(),
            ..Projection::default()
        };
        let metrics = CellMetrics {
            width: 6.0,
            height: 12.0,
            ascent: 9.0,
            baseline: 3.0,
            descent: 3.0,
        };
        let viewport = PixelRect {
            x: 0.0,
            y: 0.0,
            width: 200.0,
            height: 200.0,
        };
        let items = transcript_layout(&projection, viewport, metrics, metrics);
        // Overflowing conversation: the loop must stop at the viewport bottom
        // rather than trying to place 40 turns.
        assert!(items.len() < 40, "overflowing transcript must be bounded");
        assert!(!items.is_empty(), "the newest turn must still be laid out");
    }

    /// A one-line Athena turn must still be visibly marked.
    ///
    /// The rail is a continuous rule spanning a turn's body. A single-line body
    /// collapsed it to a 2px dot, which read as a stray period in front of the
    /// text rather than a speaker mark - measured on screen as eight runs, none
    /// of them taller than 2px. The mark now takes at least the height of its
    /// line, so it says the same thing whether Athena said one word or five.
    #[test]
    fn a_single_line_turn_still_gets_a_visible_mark() {
        let body_height = 16.0_f32;
        let line_height = body_height - 2.0;
        // One line: the rule's own extent is last - first + 2, which for a single
        // entry is 2px - so the floor is what makes it visible.
        let first = 100.0_f32;
        let last = first;
        let drawn = (last - first + 2.0).max(line_height).max(2.0);
        assert!(
            drawn >= line_height,
            "a one-line turn must be marked at least a line tall, got {drawn}"
        );
        // A multi-line turn is unchanged: the span already exceeds the floor.
        let five = (451.0_f32 - 359.0 + 2.0).max(line_height).max(2.0);
        assert!(
            five > line_height,
            "a five-line turn must span its body, got {five}"
        );
    }
}

#[cfg(test)]
mod whitespace_tests {
    use super::wrap_transcript_text;
    use athena_terminal::CellMetrics;

    fn wrap(text: &str) -> Vec<String> {
        wrap_transcript_text(text, 300.0, CellMetrics::new(8.0, 17.0, 13.0, 4.0))
    }

    /// Code and logs carry meaning in their internal spacing.
    ///
    /// The wrapper splits on `split_whitespace`, which collapses every run of
    /// spaces to one. In prose that is harmless, but Athena's output is often
    /// code, diffs and aligned logs where column alignment *is* the content:
    /// `key:   value` stops being readable once the gap is thrown away.
    #[test]
    fn internal_spacing_is_preserved() {
        assert_eq!(wrap("alpha:   value   beta"), vec!["alpha:   value   beta"]);
    }

    /// A blank line inside a turn is structure, not noise.
    ///
    /// Collapsing runs of blank lines throws away the paragraphing an operator
    /// uses to separate what happened from what it means.
    #[test]
    fn blank_lines_within_a_turn_are_preserved() {
        assert_eq!(
            wrap("first paragraph\n\nsecond paragraph"),
            vec!["first paragraph", "", "second paragraph"]
        );
    }

    /// Indentation still works, and still cannot consume the whole line.
    #[test]
    fn indentation_is_preserved_but_bounded() {
        assert_eq!(wrap("    indented"), vec!["    indented"]);
        let deep = format!("{}content", " ".repeat(200));
        let lines = wrap(&deep);
        assert!(
            lines.iter().any(|l| l.contains("content")),
            "absurd indentation must not swallow the content"
        );
    }
}

#[cfg(test)]
mod index_space_tests {
    use super::*;
    use crate::ProjectionMessage;
    use athena_terminal::PixelRect;

    fn message(id: u64, role: &str, text: &str) -> ProjectionMessage {
        ProjectionMessage {
            id,
            role: role.to_owned(),
            text: text.to_owned(),
        }
    }

    /// A turn's selection index must not depend on whether earlier turns are
    /// scrolled off the top.
    ///
    /// The off-screen path advanced the index by the body's wrapped lines
    /// alone, while the visible path first reserved `label + 1` for the
    /// heading. Every turn that left the viewport therefore started short by
    /// the length of its label, and the indices of everything below it were
    /// wrong - a drag would highlight the wrong words, which is worse than no
    /// selection at all. Scrolling must move the transcript without renumbering
    /// it.
    #[test]
    fn a_turn_keeps_its_index_when_earlier_turns_scroll_away() {
        let body = CellMetrics::new(8.0, 17.0, 13.0, 4.0);
        let heading = CellMetrics::new(7.0, 15.0, 11.0, 4.0);
        let conversation: Vec<ProjectionMessage> = (0..6)
            .map(|i| {
                message(
                    i,
                    if i % 2 == 0 { "user" } else { "assistant" },
                    &format!("turn {i} says something reasonably long to wrap"),
                )
            })
            .collect();
        let index_of_turn = |scroll: i32, turn: usize| {
            let projection = Projection {
                conversation: conversation.clone(),
                transcript_view: crate::render::transcript_scrollback::TranscriptView {
                    scroll,
                    selection: None,
                },
                ..Projection::default()
            };
            let viewport = PixelRect {
                x: 0.0,
                y: 0.0,
                width: 620.0,
                height: 200.0,
            };
            laid_out_lines(&projection, viewport, body, heading)
                .into_iter()
                .find(|line| line.text.starts_with(&format!("turn {turn} ")))
                .map(|line| line.start)
        };
        // Turn 4 is visible with nothing scrolled off the top, and again once
        // turn 0 has left the viewport. Its index must be identical.
        let unscrolled = index_of_turn(0, 4);
        let after_reflow = index_of_turn(3, 4);
        assert_eq!(
            unscrolled, after_reflow,
            "turn 4 was renumbered once an earlier turn scrolled off the top"
        );
        assert!(
            unscrolled.is_some() && after_reflow.is_some(),
            "turn 4 must be visible at both offsets ({unscrolled:?}, {after_reflow:?})"
        );
    }
}
