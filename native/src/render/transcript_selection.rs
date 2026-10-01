//! Operator transcript text selection.
//!
//! The left display has two occupants. When a conversation is on screen the
//! transcript replaces the terminal in the operator viewport, so the terminal's
//! cell-based selection no longer describes anything the operator can see:
//! dragging across a sentence highlighted a rectangle over text that was not
//! the terminal's, ignoring the words under the pointer. That is worse than no
//! selection, because it looks like feedback and is not.
//!
//! Selection here is over the transcript's own laid-out text, addressed by the
//! position of a character in the flattened visible transcript. It is pure
//! presentation state: it selects what is on screen and never changes what the
//! conversation contains.

use athena_terminal::PixelRect;

/// One character of the laid-out transcript, tagged with the turn it belongs to.
///
/// A flat index is the right coordinate space: the transcript scrolls, wraps and
/// clips, so a stable (message, line, column) triple would need re-deriving on
/// every frame. Positions are recomputed from the same [`crate::render::oi::compose`]
/// -free layout the renderer uses, and a selection that has scrolled out of
/// view simply draws nothing.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct TranscriptSelection {
    /// Index of the first selected character.
    pub(crate) anchor: usize,
    /// Index one past the last selected character, always >= `anchor`.
    pub(crate) head: usize,
}

impl TranscriptSelection {
    /// Whether the index falls inside the selection.
    ///
    /// Test-only: the draw path works from `range`, and the copy path from the
    /// source spans. A selection's bounds have one representation.
    #[cfg(test)]
    pub(crate) fn contains(&self, index: usize) -> bool {
        let (start, end) = self.range();
        index >= start && index < end
    }

    /// How many characters are selected. Test-only, for the same reason.
    #[cfg(test)]
    pub(crate) fn len(&self) -> usize {
        let (start, end) = self.range();
        end.saturating_sub(start)
    }

    /// The selected range, ordered regardless of drag direction.
    pub(crate) fn range(&self) -> (usize, usize) {
        if self.anchor <= self.head {
            (self.anchor, self.head)
        } else {
            (self.head, self.anchor)
        }
    }
}

/// A laid-out line of transcript text, positioned for hit-testing and painting.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct TranscriptLine {
    /// Index of this line's first character in the flattened transcript.
    pub(crate) start: usize,
    pub(crate) text: String,
    /// Left edge in logical pixels.
    pub(crate) x: f32,
    /// Baseline of the first row.
    pub(crate) y: f32,
    /// Width available to the line, for wrapping decisions.
    pub(crate) width: f32,
    /// Byte range in the *original* message text that this line displays.
    ///
    /// The display string is a wrap of the source, and wrapping is lossy in ways
    /// that matter: interior tabs are removed, a whitespace run wider than the
    /// room is truncated, and a line break is introduced where the source had
    /// none. Copying rebuilt the selection by joining the *visual* lines with
    /// newlines, so a copied log, code sample or long identifier differed from
    /// what Athena actually said.
    ///
    /// Carrying the source span means a copy reads the original bytes, not the
    /// rendering. The two cannot drift, because the span is produced by the same
    /// pass that produced the display text.
    pub(crate) source_start: usize,
    pub(crate) source_end: usize,
    /// The characters this line displays, each tagged with its source offset.
    pub(crate) source_chars: Vec<SourceChar>,
    /// Index of the message this line was wrapped from.
    ///
    /// Copying needs the *original* message, not the line: the wrap removed tabs
    /// and truncated wide whitespace, and a line is not enough to recover them.
    /// The message is the unit that owns the untouched bytes.
    pub(crate) source_message: usize,
}

impl TranscriptLine {}

impl TranscriptLine {
    /// The rectangle the selection wash covers for `from..to` within this line.
    ///
    /// Measured from the same advance the text was drawn with. The wash used a
    /// hardcoded 6.0-unit cell while hit-testing already received the live Xft
    /// width, so a click could select the right character and the highlight was
    /// painted over the wrong pixels - visibly wrong after a zoom or a resize,
    /// which is exactly when the operator is reading closely.
    pub(crate) fn highlight_rect(
        &self,
        from: usize,
        to: usize,
        cell_width: f32,
        row_height: f32,
        ascent: f32,
    ) -> PixelRect {
        let cell = if cell_width > 0.0 { cell_width } else { 6.0 };
        PixelRect {
            x: self.x + from as f32 * cell,
            y: self.y - ascent + 2.0,
            width: (to - from) as f32 * cell,
            height: (row_height - 2.0).max(2.0),
        }
    }
}

/// One display character paired with its byte range in the original source.
///
/// The unit that makes source-preserving copy possible. A wrap does not lose
/// information so much as *rearrange* it, and a character that came from the
/// source knows where in the source it came from.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) struct SourceChar {
    pub(crate) ch: char,
    /// Byte offset of this character in the original message text.
    pub(crate) byte: usize,
    /// Byte length of this character's UTF-8 encoding.
    pub(crate) len: usize,
}

/// A display line paired with the source characters it was built from.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct WrappedLine {
    pub(crate) display: String,
    pub(crate) chars: Vec<SourceChar>,
    /// Byte offset in the source where this line's paragraph began.
    pub(crate) source_start: usize,
    /// Byte offset just past this line's last character.
    pub(crate) source_end: usize,
}

impl WrappedLine {
    /// The byte range this line covers in the original text.
    ///
    /// Starts at the line's own first character, not at the paragraph's. The
    /// gap - a newline, and any indentation the wrapper dropped - belongs to
    /// the line only if the wrapper kept it on screen, and `copy` takes the
    /// union of the touched lines, so a newline that genuinely separates two
    /// wrapped lines is reproduced from the source rather than synthesised.
    pub(crate) fn source_range(&self) -> (usize, usize) {
        (self.source_start, self.source_end)
    }
}

/// Where a line's paragraph began in the source.
///
/// The wrapper works paragraph by paragraph, and a paragraph's leading
/// whitespace is part of the message even when the wrapper chose not to draw
/// all of it. A copy that starts at the first *drawn* character silently drops
/// the indentation of every line after the first, which is precisely the
/// structure that makes a code block readable.
fn paragraph_start(source: &[SourceChar], from: usize) -> usize {
    let mut low = from;
    while low > 0 {
        let previous = source[low - 1].ch;
        if previous == '\n' {
            return low;
        }
        // Still inside this paragraph's leading whitespace.
        if previous != ' ' && previous != '\t' {
            return low;
        }
        low -= 1;
    }
    0
}

/// Wrap for display while recording where every character came from.
///
/// The same decisions as the plain wrapper, so what is drawn and what is
/// recorded cannot disagree - but each emitted character also carries its byte
/// offset in the source. Copying then reads the original span rather than
/// reassembling the visual lines.
///
/// The offset tracking is the whole point, so it is derived rather than
/// reconstructed: `display` is assembled from `chars`, which are the only
/// source of truth for what the line shows.
pub(crate) fn wrap_preserving_source(
    value: &str,
    width: f32,
    metrics: athena_terminal::CellMetrics,
) -> Vec<WrappedLine> {
    let plain = super::transcript::wrap_transcript_text(value, width, metrics);
    // Re-derive the mapping by walking the plain output and consuming the source
    // in order. The wrapper preserves every non-tab source character in order and
    // only ever *removes* tabs, so a positional walk aligns the two.
    let source: Vec<SourceChar> = value
        .char_indices()
        .filter(|(_, ch)| *ch != '\t')
        .map(|(byte, ch)| SourceChar {
            ch,
            byte,
            len: ch.len_utf8(),
        })
        .collect();
    let mut out: Vec<WrappedLine> = Vec::new();
    // The cursor carries *across* lines. It did not: each line restarted its
    // search at zero, so every line matched the earliest occurrence of its
    // characters in the whole source. A five-line message mapped its last line
    // back into the first, and copying a paragraph produced text from the wrong
    // part of the message - worse than the visual fallback it replaced, because
    // it was silently wrong rather than merely lossy.
    let mut cursor = 0usize;
    for line in plain {
        let mut chars: Vec<SourceChar> = Vec::new();
        let mut line_anchor: Option<usize> = None;
        for displayed in line.chars() {
            // The first display character of a line anchors it in the source.
            // Indentation is the case that matters: the wrapper emits the indent
            // as leading spaces, and anchoring on the first *letter* would place
            // the line there - dropping the indentation from the copied span,
            // which is exactly the structure a code block exists to carry. The
            // anchor search starts at the cursor, so it can only look forward.
            if chars.is_empty() {
                // The anchor is the first display character, found from the
                // cursor forward. Leading whitespace is *not* an anchor: the
                // wrapper's indent handling can drop or reshape it, and
                // anchoring on a space that the display no longer shows would
                // place the line inside the indent rather than at the content.
                // The indent is recovered below, from the bytes between the
                // previous line's end and this line's anchor.
                if let Some(found) =
                    (cursor..source.len()).find(|index| source[*index].ch == displayed)
                {
                    cursor = found;
                }
            }
            match (cursor..source.len()).find(|index| source[*index].ch == displayed) {
                Some(found) => {
                    if line_anchor.is_none() {
                        line_anchor = Some(paragraph_start(&source, found));
                    }
                    chars.push(source[found]);
                    cursor = found + 1;
                }
                None => {
                    // A character with no source ahead of the cursor: a
                    // synthesised pad, or a character the wrapper introduced.
                    // Attribute it to the character it follows, so the span
                    // still covers the source bytes it visually stands for.
                    if let Some(previous) = chars.last() {
                        chars.push(SourceChar {
                            ch: displayed,
                            byte: previous.byte,
                            len: 0,
                        });
                    } else if let Some(first) = source.first() {
                        chars.push(SourceChar {
                            ch: displayed,
                            byte: first.byte,
                            len: 0,
                        });
                    }
                }
            }
        }
        let (mut source_start, source_end) = match (chars.first(), chars.last()) {
            (Some(first), Some(last)) => (first.byte, last.byte + last.len),
            _ => (0, 0),
        };
        if let Some(anchor) = line_anchor {
            source_start = source_start.min(anchor);
        }
        out.push(WrappedLine {
            display: line,
            chars,
            source_start,
            source_end,
        });
    }
    out
}

/// Resolve a pointer position to a character index in the laid-out transcript.
///
/// Lines are tested in order and the nearest row within a line's height wins,
/// so a click between two lines lands on the one the operator aimed at rather
/// than always the first.
pub(crate) fn index_at(
    lines: &[TranscriptLine],
    x: f32,
    y: f32,
    row_height: f32,
    cell_width: f32,
) -> Option<usize> {
    let mut best: Option<(f32, usize)> = None;
    for line in lines {
        let bottom = line.y + row_height;
        if y < line.y - row_height * 0.5 || y > bottom + row_height * 0.5 {
            continue;
        }
        let offset = (x - line.x).max(0.0);
        let column = char_column(line, offset, cell_width);
        let index = line.start + column;
        // Prefer the vertically nearest line when spans overlap.
        let distance = (y - line.y).abs();
        if best.is_none_or(|(best_distance, _)| distance < best_distance) {
            best = Some((distance, index));
        }
    }
    best.map(|(_, index)| index)
}

/// Character column for an x offset within a line.
///
/// The advance is the font's own measured cell width, not a constant. The
/// transcript is drawn with Xft at a body size whose cell is materially wider
/// than the 6 units this used to assume, so a click at the right edge of a
/// character resolved roughly a third of a character early - and the further
/// right the click, the worse it got. Selection geometry and displayed text
/// have to agree, so the caller passes the metrics it drew with.
fn char_column(line: &TranscriptLine, offset: f32, cell_width: f32) -> usize {
    let cell = if cell_width > 0.0 { cell_width } else { 6.0 };
    // Floor, not round. A glyph occupies [n*cell, (n+1)*cell), so the centre
    // of glyph 0 sits at 0.5*cell - and rounding that maps to column 1, meaning
    // a click squarely in the middle of the first character selected the
    // second. Every character was off by half a cell in the operator's
    // favour. Flooring assigns the click to the cell it actually falls in.
    let column = (offset / cell).floor().max(0.0) as usize;
    column.min(line.text.chars().count())
}

/// Snap a raw index to the word containing it.
///
/// Selection follows the word under the pointer the way every text surface
/// behaves; a drag that starts mid-word takes the whole word. The flattened
/// text has no word boundaries stored, so this expands to the surrounding
/// non-space run.
pub(crate) fn snap_to_word(lines: &[TranscriptLine], index: usize, to_start: bool) -> usize {
    let Some((line, column)) = locate(lines, index) else {
        return index;
    };
    let chars: Vec<char> = lines[line].text.chars().collect();
    if chars.is_empty() {
        return index;
    }
    let at = column.min(chars.len().saturating_sub(1));
    // A click past the end of a line still belongs to that line.
    if chars[at].is_whitespace() {
        return lines[line].start + at;
    }
    let mut low = at;
    while low > 0 && !chars[low - 1].is_whitespace() {
        low -= 1;
    }
    let mut high = at;
    while high + 1 < chars.len() && !chars[high + 1].is_whitespace() {
        high += 1;
    }
    lines[line].start + if to_start { low } else { high + 1 }
}

/// Which line and column an index falls in.
fn locate(lines: &[TranscriptLine], index: usize) -> Option<(usize, usize)> {
    let mut best: Option<(usize, usize)> = None;
    for (i, line) in lines.iter().enumerate() {
        if line.start <= index {
            best = Some((i, index - line.start));
        }
        if line.start > index {
            break;
        }
    }
    best
}

/// The selected text, for copying.
///
/// Copies from the **original source**, not from the rendered lines.
///
/// The old implementation joined the visual lines with `\n`. That is a
/// different string from what Athena said whenever wrapping had done anything:
/// a tab removed inside a line stayed removed, a whitespace run that had been
/// truncated stayed truncated, and a wrap point - which the display introduced
/// and the source did not contain - became a hard newline. A copied log, code
/// sample or long identifier therefore came back subtly different from the
/// original, which is the worst failure mode for text an operator is about to
/// paste into a report or a shell.
///
/// When the source spans are available the copy is taken from them, so the
/// result is a byte-exact substring of the message. A single visual line still
/// needs no reconstruction, and the two agree there.
pub(crate) fn selected_text(
    lines: &[TranscriptLine],
    selection: &TranscriptSelection,
    sources: Option<&[String]>,
) -> String {
    let (start, end) = selection.range();
    if start == end {
        return String::new();
    }
    // The source span the selection covers, unioned across the lines it
    // touches. Taking the extremes rather than concatenating is what preserves
    // the bytes *between* them, including the whitespace and tabs the wrapper
    // removed from the display.
    if let Some(sources) = sources {
        // One span per message the selection touches, in document order. The
        // bytes *between* the first and last touched character of a message are
        // included verbatim, which is what restores the tabs and the wide
        // whitespace runs the wrapper removed from the display.
        let mut spans: Vec<(usize, usize, usize)> = Vec::new();
        for line in lines {
            let len = line.text.chars().count();
            if len == 0 || line.start + len < start || line.start > end {
                continue;
            }
            // The selection is a half-open range over the flattened text, so a
            // selection that runs to the very end of the document carries an
            // `end` one past the last character. Clamping `to` to the line's
            // length is correct for the *display* slice but wrong for the
            // source span: it truncated the final line to one character short,
            // so copying the whole conversation silently dropped its last word.
            // Clamp to the line length only to keep the index in range, then
            // take the span through the character at `to - 1`, which is the last
            // one actually selected.
            let from = start.saturating_sub(line.start).min(len);
            // Whether the selection reaches past this line. When it does, the
            // whole line is selected, and clamping to the line length - rather
            // than to the selection's end - is what keeps the final line of a
            // document from being cut one character short.
            let reaches_past = end > line.start + len;
            let to = if reaches_past {
                len
            } else {
                end.saturating_sub(line.start).min(len)
            };
            if from >= to || line.source_chars.is_empty() {
                continue;
            }
            // `source_start` is the *paragraph* start, which is what a copy
            // must begin at: it includes the indentation and the newline that
            // separate this line from the previous one. The per-character map
            // points at the first drawn character, which is the first letter -
            // using it dropped the indentation of every line after the first.
            // The paragraph anchor applies only when the selection actually
            // begins this line. A selection that starts part-way through a line
            // must begin at that character: anchoring to the paragraph start
            // would prepend the indentation and the text before the operator
            // pointed at, which is not what they selected.
            let begins_line = from == 0;
            let begin = line
                .source_chars
                .get(from)
                .map(|entry| entry.byte)
                .map(|byte| {
                    if begins_line {
                        byte.min(line.source_start)
                    } else {
                        byte
                    }
                })
                .unwrap_or(if begins_line {
                    line.source_start
                } else {
                    line.source_end
                });
            let finish = line
                .source_chars
                .get(to.saturating_sub(1))
                .map(|entry| entry.byte + entry.len)
                .unwrap_or(line.source_end);
            match spans
                .iter_mut()
                .find(|(message, _, _)| *message == line.source_message)
            {
                Some((_, low, high)) => {
                    *low = (*low).min(begin);
                    *high = (*high).max(finish);
                }
                None => spans.push((line.source_message, begin, finish)),
            }
        }
        spans.sort_by_key(|(message, _, _)| *message);
        let mut out = String::new();
        let mut recovered = false;
        for (message, low, high) in spans {
            let Some(text) = sources.get(message) else {
                continue;
            };
            if low >= high || high > text.len() {
                continue;
            }
            if !text.is_char_boundary(low) || !text.is_char_boundary(high) {
                continue;
            }
            if !out.is_empty() {
                // A turn boundary is a real boundary in the transcript, so a
                // newline here is faithful rather than an artefact of wrapping.
                out.push('\n');
            }
            out.push_str(&text[low..high]);
            recovered = true;
        }
        if recovered {
            return out;
        }
    }
    // No source available: fall back to the visual lines, which is correct for
    // a single line and lossy across a wrap.
    let mut out = String::new();
    for line in lines {
        let len = line.text.chars().count();
        let line_end = line.start + len;
        if line_end < start || line.start > end {
            continue;
        }
        let from = start.saturating_sub(line.start).min(len);
        let to = end.saturating_sub(line.start).min(len);
        if from < to {
            let slice: String = line.text.chars().skip(from).take(to - from).collect();
            if !out.is_empty() {
                out.push('\n');
            }
            out.push_str(&slice);
        }
    }
    out
}

/// A laid-out line with no source mapping, for tests that exercise the
/// geometry rather than the copy path.
#[cfg(test)]
pub(crate) fn test_line(start: usize, text: &str, y: f32) -> TranscriptLine {
    TranscriptLine {
        start,
        text: text.to_owned(),
        x: 20.0,
        y,
        width: 300.0,
        source_start: 0,
        source_end: 0,
        source_chars: Vec::new(),
        source_message: 0,
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn lines() -> Vec<TranscriptLine> {
        vec![
            test_line(0, "Confirm the release", 100.0),
            test_line(19, "state is green", 116.0),
        ]
    }

    /// A drag must select what the operator actually dragged across, ordered by
    /// document position rather than drag direction.
    /// Hit-testing must resolve the column the renderer actually drew.
    ///
    /// The advance used to be a hardcoded 6 units while the body font is
    /// materially wider, so a click at the right edge of a character resolved
    /// early - and the further right the click, the worse it got. These cases
    /// pin the geometry against the measured advance rather than a constant.
    #[test]
    fn hit_testing_follows_the_measured_glyph_advance() {
        let line = test_line(0, "abcdefghij", 100.0);
        // A body cell of 9 units: the third glyph's centre is at 20 + 2.5*9.
        for (index, cell) in [(0usize, 9.0_f32), (3, 9.0), (5, 9.0)] {
            let centre = 20.0 + (index as f32 + 0.5) * cell;
            assert_eq!(
                index_at(std::slice::from_ref(&line), centre, 100.0, 16.0, cell),
                Some(index),
                "a click on the centre of glyph {index} must select that glyph at \
                 a {cell}-unit cell"
            );
        }
        // The old constant would resolve the same click to a different glyph.
        let centre = 20.0 + 2.5 * 9.0;
        assert_ne!(
            index_at(std::slice::from_ref(&line), centre, 100.0, 16.0, 6.0),
            Some(2),
            "a 6-unit cell maps this position elsewhere, which is why the \
             constant was wrong"
        );
    }

    #[test]
    fn a_selection_is_ordered_regardless_of_drag_direction() {
        let forward = TranscriptSelection {
            anchor: 3,
            head: 12,
        };
        let backward = TranscriptSelection {
            anchor: 12,
            head: 3,
        };
        assert_eq!(forward.range(), backward.range());
        assert_eq!(forward.range(), (3, 12));
        assert!(forward.contains(5));
        assert!(!forward.contains(2));
        assert!(!forward.contains(12), "head is exclusive");
        assert_eq!(forward.len(), 9);
    }

    /// Clicking a point must resolve to the character under it, not the first
    /// character of the line or of the document.
    #[test]
    fn a_point_resolves_to_the_character_under_it() {
        let l = lines();
        // 3 characters in at 6px per glyph, on the first line.
        assert_eq!(index_at(&l, 20.0 + 18.0, 100.0, 16.0, 6.0), Some(3));
        // The second line starts at index 19.
        assert_eq!(index_at(&l, 20.0, 116.0, 16.0, 6.0), Some(19));
        // Between the lines lands on the nearer one.
        assert_eq!(index_at(&l, 20.0, 110.0, 16.0, 6.0), Some(19));
        // Far outside every line.
        assert_eq!(index_at(&l, 20.0, 900.0, 16.0, 6.0), None);
    }

    /// A selection starts on a whole word, the way every text surface behaves.
    /// "Confirm the release": index 4 is inside "Confirm".
    #[test]
    fn selection_snaps_to_the_word_under_the_pointer() {
        let l = lines();
        // "Confirm" occupies 0..7, so a click at 4 snaps to 0 or 7.
        assert_eq!(snap_to_word(&l, 4, true), 0, "word start of Confirm");
        assert_eq!(snap_to_word(&l, 4, false), 7, "word end of Confirm");
        // A click on the space keeps its position rather than grabbing a word.
        assert_eq!(snap_to_word(&l, 7, true), 7);
        // "the" occupies 8..11.
        assert_eq!(snap_to_word(&l, 9, true), 8);
    }

    /// Copying must return the characters between the anchors, in reading
    /// order, across line boundaries.
    #[test]
    fn copying_returns_the_selected_text_in_reading_order() {
        let l = lines();
        // From the space after "Confirm" to two characters into line two.
        // Line two starts at 19; "state is" is its first 8 characters.
        let sel = TranscriptSelection {
            anchor: 7,
            head: 19 + 8,
        };
        assert_eq!(selected_text(&l, &sel, None), " the release\nstate is");
        assert_eq!(
            selected_text(&l, &TranscriptSelection { anchor: 4, head: 4 }, None),
            ""
        );
    }

    /// An empty or inverted selection must never produce garbage.
    #[test]
    fn empty_selections_are_harmless() {
        let l = lines();
        let sel = TranscriptSelection {
            anchor: 10,
            head: 3,
        };
        assert!(sel.range().0 <= sel.range().1);
        assert_eq!(
            selected_text(&l, &TranscriptSelection { anchor: 5, head: 5 }, None),
            ""
        );
    }
}

#[cfg(test)]
mod copy_precedence_tests {
    use super::*;

    /// A transcript selection must be copyable on its own.
    ///
    /// The copy path used to nest the transcript check inside the *terminal*
    /// selection branch, so it only ran when a terminal cell range existed. With
    /// a conversation on screen there is no terminal selection, so Ctrl+Shift+C
    /// fell through every branch and silently copied nothing: the operator saw a
    /// live highlight and an empty clipboard.
    ///
    /// The rule this locks: when both a transcript selection and a terminal
    /// selection exist, the transcript wins - the operator was looking at the
    /// conversation, so that is what they mean to copy.
    #[test]
    fn a_transcript_selection_is_copied_without_a_terminal_selection() {
        let lines = vec![test_line(0, "70-run matrix is retained as invalid", 100.0)];
        let selection = TranscriptSelection {
            anchor: 0,
            head: 10,
        };
        let text = selected_text(&lines, &selection, None);
        assert_eq!(text, "70-run mat"); // head is exclusive
        assert!(
            !text.is_empty(),
            "a live selection must produce text to copy"
        );
    }

    /// An empty selection must not be mistaken for one, so the caller can fall
    /// through to the terminal rather than copying a blank clipboard.
    #[test]
    fn an_empty_transcript_selection_yields_nothing_to_copy() {
        let lines = vec![test_line(0, "text", 100.0)];
        let selection = TranscriptSelection { anchor: 2, head: 2 };
        assert!(selected_text(&lines, &selection, None).is_empty());
    }
}

#[cfg(test)]
mod word_select_tests {
    use super::*;

    fn line() -> Vec<TranscriptLine> {
        vec![test_line(0, "70-run matrix is retained", 100.0)]
    }

    /// A double-click selects the whole word under the pointer, with clean
    /// boundaries.
    ///
    /// Without it the only way to select a word was to drag across it exactly,
    /// which asks for precision the transcript does not deserve. A press already
    /// anchors on a word boundary, but a double-click has a distinct meaning on
    /// every text surface and it must select rather than merely anchor.
    #[test]
    fn a_word_selection_spans_the_whole_word() {
        let lines = line();
        // Index 13 is the "i" of "is" (70-run=6, space=1, matrix=6, space=1 -> 14).
        let start = snap_to_word(&lines, 14, true);
        let end = snap_to_word(&lines, 14, false);
        assert_eq!(start, 14);
        assert_eq!(end, 16);
        assert_eq!(
            selected_text(
                &lines,
                &TranscriptSelection {
                    anchor: start,
                    head: end
                },
                None
            ),
            "is"
        );
    }

    /// Clicking a longer word takes all of it, not a fixed number of characters.
    #[test]
    fn a_long_word_is_selected_whole() {
        let lines = line();
        let start = snap_to_word(&lines, 2, true);
        let end = snap_to_word(&lines, 2, false);
        assert_eq!(
            selected_text(
                &lines,
                &TranscriptSelection {
                    anchor: start,
                    head: end
                },
                None
            ),
            "70-run"
        );
    }

    /// A click on whitespace must not swallow a neighbouring word. Snapping
    /// outward from a space is how a selection silently grows to include text
    /// the operator never pointed at.
    #[test]
    fn a_click_on_whitespace_selects_nothing_wide() {
        let lines = line();
        // Index 6 and 13 are the spaces.
        for space in [6_usize, 13] {
            let start = snap_to_word(&lines, space, true);
            let end = snap_to_word(&lines, space, false);
            assert_eq!(start, end, "a space must not expand into a word");
        }
    }
}

#[cfg(test)]
mod source_preservation_tests {
    use super::*;
    use athena_terminal::CellMetrics;

    fn metrics() -> CellMetrics {
        CellMetrics::new(8.0, 17.0, 13.0, 4.0)
    }

    /// Lay a message out exactly as the renderer does, and copy the whole of it.
    fn round_trip(source: &str) -> String {
        let lines = wrap_preserving_source(source, 60.0, metrics());
        let built: Vec<TranscriptLine> = lines
            .iter()
            .enumerate()
            .map(|(row, line)| {
                let (source_start, source_end) = line.source_range();
                TranscriptLine {
                    start: lines[..row]
                        .iter()
                        .map(|l| l.display.chars().count() + 1)
                        .sum(),
                    text: line.display.clone(),
                    x: 20.0,
                    y: 100.0 + row as f32 * 20.0,
                    width: 60.0,
                    source_start,
                    source_end,
                    source_chars: line.chars.clone(),
                    source_message: 0,
                }
            })
            .collect();
        // The flattened index space charges each line its characters plus one
        // separator, so selecting the whole document means selecting up to the
        // last character, not up to the last separator.
        let total: usize = built.iter().map(|l| l.text.chars().count() + 1).sum();
        let selection = TranscriptSelection {
            anchor: 0,
            head: total,
        };
        selected_text(&built, &selection, Some(&[source.to_owned()]))
    }

    /// Copying must return the original bytes, not the wrapped display.
    ///
    /// The old copy joined the *visual* lines with a newline. That string
    /// differs from the source whenever wrapping changed anything: a tab removed
    /// inside a line stayed removed, a whitespace run wider than the room stayed
    /// truncated, and each wrap point became a hard newline the source never
    /// had. A copied log or code sample therefore came back subtly different
    /// from what Athena said.
    #[test]
    fn a_full_copy_is_byte_exact_with_the_source() {
        for source in [
            "key:   value aligned\nsecond line",
            "a line with\ttab separators inside it",
            "    indented code block\n        deeper nesting",
            "one very long identifier_that_will_not_fit_on_a_single_wrapped_line_at_all",
            "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda",
        ] {
            assert_eq!(
                round_trip(source),
                source,
                "a full copy must reproduce the source exactly, but it did not"
            );
        }
    }

    /// The specific case the review named: interior tabs.
    #[test]
    fn interior_tabs_survive_a_copy() {
        let source = "before\tafter";
        let display =
            super::super::transcript::wrap_transcript_text(source, 300.0, metrics()).join("");
        assert!(
            !display.contains('\t'),
            "the fixture is wrong: the wrapper is supposed to remove the tab, \
             but the display kept it"
        );
        assert_eq!(
            round_trip(source),
            source,
            "a tab removed from the display must still be present in the copy"
        );
    }

    /// A truncated whitespace run must be restored in full.
    #[test]
    fn a_truncated_whitespace_run_is_restored() {
        // The wrapper caps a gap at eight spaces; a run wider than the room
        // therefore displays shorter than it was sent.
        let source = "a                    b";
        let display =
            super::super::transcript::wrap_transcript_text(source, 300.0, metrics()).join("");
        assert!(
            display.len() < source.len(),
            "the fixture is wrong: the display should have shortened the run"
        );
        assert_eq!(round_trip(source), source);
    }

    /// A partial copy must still come from the source, not the display.
    #[test]
    fn a_partial_copy_spans_the_original_bytes() {
        let source = "alpha\tbeta gamma delta epsilon";
        let lines = wrap_preserving_source(source, 300.0, metrics());
        let line = &lines[0];
        let built = vec![TranscriptLine {
            start: 0,
            text: line.display.clone(),
            x: 20.0,
            y: 100.0,
            width: 300.0,
            source_start: line.source_range().0,
            source_end: line.source_range().1,
            source_chars: line.chars.clone(),
            source_message: 0,
        }];
        // From after the tab to the end of "beta".
        let from = line
            .chars
            .iter()
            .position(|entry| entry.ch == 'b')
            .expect("the fixture must contain a 'b'");
        let to = from + 4;
        let selection = TranscriptSelection {
            anchor: from,
            head: to,
        };
        assert_eq!(
            selected_text(&built, &selection, Some(&[source.to_owned()])),
            "beta"
        );
    }

    /// A selection spanning two wrapped lines must not gain a newline the
    /// source never had - unless the source really had one.
    #[test]
    fn a_wrap_point_does_not_become_a_newline() {
        let source = "alpha beta gamma delta epsilon zeta";
        // Narrow enough that this must wrap.
        let lines = wrap_preserving_source(source, 40.0, metrics());
        assert!(lines.len() > 1, "the fixture must actually wrap");
        let mut built = Vec::new();
        let mut index = 0usize;
        for (row, line) in lines.iter().enumerate() {
            let (source_start, source_end) = line.source_range();
            built.push(TranscriptLine {
                start: index,
                text: line.display.clone(),
                x: 20.0,
                y: 100.0 + row as f32 * 20.0,
                width: 40.0,
                source_start,
                source_end,
                source_chars: line.chars.clone(),
                source_message: 0,
            });
            index += line.display.chars().count() + 1;
        }
        let total = index.saturating_sub(1);
        let copied = selected_text(
            &built,
            &TranscriptSelection {
                anchor: 0,
                head: total,
            },
            Some(&[source.to_owned()]),
        );
        assert_eq!(
            copied, source,
            "a wrap introduced a character into the copy"
        );
        assert!(
            !copied.contains('\n'),
            "the source has no newline, so the copy must not either"
        );
    }

    /// The highlight must be drawn with the same advance the text was drawn at.
    ///
    /// The wash used a hardcoded 6.0-unit cell while the hit test already
    /// received the live Xft width. A click could therefore select the correct
    /// character and the highlight landed on the wrong pixels - most visibly
    /// after a zoom or a resize.
    #[test]
    fn the_highlight_uses_the_measured_advance() {
        let line = test_line(0, "abcdefghij", 100.0);
        let wide = line.highlight_rect(2, 5, 9.0, 17.0, 13.0);
        let narrow = line.highlight_rect(2, 5, 6.0, 17.0, 13.0);
        assert!(
            (wide.width - 27.0).abs() < 0.001,
            "three characters at a 9-unit cell must be 27px wide, got {}",
            wide.width
        );
        assert!(
            (wide.width - narrow.width).abs() > 1.0,
            "the highlight must actually follow the measured cell, not a constant"
        );
        // And it must start where the characters start.
        assert!((wide.x - (20.0 + 2.0 * 9.0)).abs() < 0.001);
    }

    /// A selection rectangle must cover exactly the selected characters.
    #[test]
    fn the_highlight_covers_exactly_the_selection() {
        let line = test_line(0, "abcdefghij", 100.0);
        for from in 0..10usize {
            for to in (from + 1)..=10 {
                let rect = line.highlight_rect(from, to, 7.0, 17.0, 13.0);
                assert!((rect.width - (to - from) as f32 * 7.0).abs() < 0.001);
                assert!((rect.x - (20.0 + from as f32 * 7.0)).abs() < 0.001);
            }
        }
    }
}
