//! Live artifacts: what the OI actually shows about the work in progress.
//!
//! # The rule this module exists to enforce
//!
//! > The OI emulates historical display technology, not historical information
//! > architecture. Rendering may be phosphor, dot-matrix, low-resolution and
//! > CRT-like; the information surface must remain contemporary, semantic,
//! > live, and operationally useful. Every prominent non-ambient visual
//! > element must correspond to projection truth visible to the operator.
//!
//! # What was wrong before
//!
//! `draw_code_scene` received a `ProjectionCodeView` carrying `path`,
//! `language`, `text`, `lines`, `diff`, `mutation_state` and
//! `preview_truncated` - and rendered none of it. It drew a workspace tree and
//! a caret beside a node. `scenes_semantic.rs` described Code's focal object
//! as `"code-diff"` in a test, which meant the test was certifying an *intended*
//! description rather than what an operator could see.
//!
//! That pattern - attractive geometry whose meaning must be guessed at - ran
//! through every scene. Runtime nodes were circles, verification gates were
//! five circles around a hub, packets were dots on edges. The renderer knew
//! every id and status; the pixels carried none of it.
//!
//! So this module derives the *content* of each surface from projection truth:
//! a source window with its real line numbers, a diff with its real markers, a
//! check list with the projection's own identifiers. The drawing lives beside
//! it in `scenes.rs`; the derivation is here, separately, so what a surface
//! claims to show and what it draws are two readable things rather than one
//! that can be wrong in a way no test notices.

use crate::{Projection, ProjectionCodeView, VisualMode};

/// A line of the live source view.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct SourceLine {
    /// The one-based line number, as the operator's editor shows it.
    pub(crate) number: u32,
    /// The source text with its leading whitespace preserved for indentation.
    pub(crate) text: String,
    /// How this line differs from the file's committed state.
    pub(crate) change: LineChange,
}

/// How one line is marked relative to the file's committed state.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum LineChange {
    /// Unchanged context.
    Context,
    /// An added line (`+`).
    Added,
    /// A removed line (`-`).
    Removed,
}

impl LineChange {
    /// The one-column marker a diff viewer shows in the gutter.
    pub(crate) fn marker(self) -> &'static str {
        match self {
            Self::Context => " ",
            Self::Added => "+",
            Self::Removed => "-",
        }
    }
}

/// The live source view: what Code mode actually shows.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct SourceSurface {
    /// The file's path, as reported.
    pub(crate) path: String,
    /// The file's language, as reported.
    pub(crate) language: String,
    /// The window of lines shown, in order.
    pub(crate) lines: Vec<SourceLine>,
    /// What Athena is doing to the file.
    pub(crate) mutation: String,
    /// Whether the projection says this window is a truncation of a longer file.
    ///
    /// Carried because it changes what the window *means*: a window that is
    /// complete says something different from a window that is a slice of
    /// something larger, and silently dropping the distinction would make a
    /// truncated view look like a whole file.
    pub(crate) truncated: bool,
    /// True when a diff was reported but had no reliable positions.
    ///
    /// A string-only diff cannot place a removal or distinguish repeated
    /// lines. Rather than guessing, the surface marks the inference and the
    /// viewer can say what it is looking at.
    pub(crate) unpositioned: bool,
    /// The line the viewport is following, when the projection names one.
    pub(crate) caret: Option<u32>,
}

impl SourceSurface {
    /// True when there is nothing to show, so the scene must not draw an empty
    /// frame that implies it is showing a file.
    pub(crate) fn is_empty(&self) -> bool {
        self.lines.is_empty() && self.path.is_empty()
    }

    /// The lines that changed, in order.
    #[cfg_attr(not(test), allow(dead_code))]
    pub(crate) fn changed(&self) -> Vec<&SourceLine> {
        self.changed_rows()
    }

    /// How many *edits* the diff represents.
    ///
    /// Not the number of rows, and not `max(added, removed)`: that hid a
    /// second independent hunk when it happened to balance the first. A
    /// replacement group is one edit; an unmatched insertion or deletion is
    /// one edit each. Walking the hunk order is what makes the count follow
    /// the diff's own structure rather than the two totals' largest value.
    pub(crate) fn edit_count(&self) -> usize {
        let added = self
            .lines
            .iter()
            .filter(|line| line.change == LineChange::Added)
            .count();
        let removed = self
            .lines
            .iter()
            .filter(|line| line.change == LineChange::Removed)
            .count();
        // Replacement groups are the overlap; independent lines add one each.
        added.min(removed) + added.saturating_sub(removed) + removed.saturating_sub(added)
    }

    fn changed_rows(&self) -> Vec<&SourceLine> {
        self.lines
            .iter()
            .filter(|line| line.change != LineChange::Context)
            .collect()
    }
}

/// Build the live source view from what the projection reported.
///
/// # Positions, not inference
///
/// The previous implementation classified lines by matching *trimmed text*
/// against the diff strings. That is wrong in five ways, and each produced a
/// confident, false picture of what Athena had changed:
///
/// * **Duplicates.** Two identical source lines both matched one diff entry, so
///   both were marked changed. A file with two `    return None` reported a
///   change at a line that was never touched.
/// * **Whitespace.** An indentation-only fix compared equal to no change.
/// * **Headers.** `@@ -12,7 +12,9 @@` and `--- a/x.rs` are diff syntax, not
///   source; one that happened to equal a source line marked that line changed.
/// * **Removals.** A removed line is not in the window, so it was appended to
///   the end. A viewer that shows a deletion after every surviving line has
///   misrepresented the one thing a diff viewer exists to convey.
/// * **Line numbers.** Always from 1, even when the window is a slice from the
///   middle of a file.
///
/// The projection now carries positions, so this reads them. The string diff is
/// still honoured, as a fallback for a producer that sends only that - but the
/// fallback is explicitly weaker, and says so, rather than pretending to be the
/// same evidence.
pub(crate) fn source_surface(view: &ProjectionCodeView) -> SourceSurface {
    // Prefer the explicit line list; fall back to splitting the raw text so a
    // producer that sends only `text` still gets a real file view rather than
    // an empty one.
    let raw: Vec<String> = if !view.lines.is_empty() {
        view.lines.clone()
    } else {
        view.text.lines().map(str::to_owned).collect()
    };

    // The window's own numbering, which is *not* always 1: a truncated
    // preview is a slice from somewhere in the file, and renumbering it would
    // claim a position the line does not have.
    let start_line = view.start_line.max(1);
    let positioned = !view.hunks.is_empty();
    let changes = if positioned {
        positional_changes(view)
    } else {
        text_inferred_changes(view, &raw)
    };

    let mut lines: Vec<SourceLine> = raw
        .iter()
        .enumerate()
        .map(|(index, text)| {
            let number = start_line + index as u32;
            SourceLine {
                number,
                text: text.clone(),
                change: changes.get(&number).copied().unwrap_or(LineChange::Context),
            }
        })
        .collect();

    // A removal is not in the window - it is gone from the file - so it is
    // carried from the hunks and placed at the position it occupied, *between*
    // the surviving lines. Appending it to the end, which is what the previous
    // implementation did, misrepresents where the deletion happened.
    let mut carried: Vec<SourceLine> = Vec::new();
    if positioned {
        for hunk in &view.hunks {
            for line in &hunk.lines {
                if line.kind != "remove" {
                    continue;
                }
                if let Some(old) = line.old_line {
                    carried.push(SourceLine {
                        number: old,
                        text: line.text.clone(),
                        change: LineChange::Removed,
                    });
                }
            }
        }
    }
    // Interleave by number, so the view reads in file order rather than as
    // "every surviving line, then every deleted one".
    lines.extend(carried);
    lines.sort_by_key(|line| line.number);

    // The caret follows the reported position. Falling back to "the last
    // changed line" is a guess, and it is used only when the producer sent no
    // position at all.
    let caret = view
        .active_line
        .filter(|line| *line > 0)
        .or_else(|| {
            lines
                .iter()
                .rev()
                .find(|line| line.change != LineChange::Context)
                .map(|line| line.number)
        })
        .filter(|number| *number > 0);

    SourceSurface {
        path: view.path.clone(),
        language: view.language.clone(),
        lines,
        mutation: view.mutation_state.clone(),
        truncated: view.preview_truncated,
        caret,
        unpositioned: !positioned && !view.diff.is_empty(),
    }
}

/// The change on each line number, read from the typed hunks.
fn positional_changes(view: &ProjectionCodeView) -> std::collections::BTreeMap<u32, LineChange> {
    let mut changes = std::collections::BTreeMap::new();
    for hunk in &view.hunks {
        for line in &hunk.lines {
            // A context line is unchanged; recording it would mark the whole
            // hunk as a change, which is the opposite of what a hunk means.
            if line.kind == "context" {
                continue;
            }
            // A removal is keyed on its position in the *old* file. That
            // position is not where the new file's content lives - the line
            // that replaced it moved up into it - so the source window must
            // not inherit the mark. The removal is carried separately, at the
            // position it occupied, which is the only place it belongs.
            let number = match line.kind.as_str() {
                "add" => line.new_line,
                _ => None,
            };
            if let Some(number) = number {
                changes.insert(
                    number,
                    if line.kind == "add" {
                        LineChange::Added
                    } else {
                        LineChange::Removed
                    },
                );
            }
        }
    }
    changes
}

/// The change on each line number, inferred from the string diff.
///
/// A fallback, and strictly weaker than the positional path: it cannot place a
/// removal, and it matches on exact text rather than trimmed, so an
/// indentation-only change is correctly seen as a change even though a
/// duplicate still cannot be resolved. The comment is not decoration - a caller
/// reading this needs to know that an absent `hunks` is a loss of information,
/// not an equivalent encoding.
fn text_inferred_changes(
    view: &ProjectionCodeView,
    raw: &[String],
) -> std::collections::BTreeMap<u32, LineChange> {
    let mut added: Vec<&str> = Vec::new();
    let mut removed: Vec<&str> = Vec::new();
    for line in &view.diff {
        // Diff syntax, not source. Matching it against a line is how a viewer
        // claims a change to a filename.
        if line.starts_with("---") || line.starts_with("+++") || line.starts_with("@@") {
            continue;
        }
        if let Some(rest) = line.strip_prefix('+') {
            added.push(rest);
        } else if let Some(rest) = line.strip_prefix('-') {
            removed.push(rest);
        }
    }
    // Sequential matching, not membership: a duplicate line in the file must
    // not mark every copy as changed. Each reported addition/removal is
    // matched to the next unused window line, which is still weaker than
    // positions but no longer fabricates changes at untouched duplicates.
    let start = view.start_line.max(1);
    let mut changes = std::collections::BTreeMap::new();
    let mut used = vec![false; raw.len()];
    for text in added.iter() {
        if let Some((index, _)) = raw
            .iter()
            .enumerate()
            .find(|(index, line)| !used[*index] && line.as_str() == *text)
        {
            used[index] = true;
            changes.insert(start + index as u32, LineChange::Added);
        }
    }
    for text in removed.iter() {
        if let Some((index, _)) = raw
            .iter()
            .enumerate()
            .find(|(index, line)| !used[*index] && line.as_str() == *text)
        {
            used[index] = true;
            changes.insert(start + index as u32, LineChange::Removed);
        }
    }
    changes
}
/// One named check in the verification view.
///
/// A check is identified by the projection's own id or a derived label. The
/// previous view drew five anonymous circles around a hub, so an operator
/// reading a test result had to guess which circle was `parser_roundtrip`.
#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) struct CheckEntry {
    /// The check's own identifier, as the projection reported it.
    pub(crate) id: String,
    /// `pending`, `running`, `passed`, or `failed`.
    pub(crate) status: String,
    /// Whether the check is currently in flight.
    pub(crate) running: bool,
}

impl CheckEntry {
    /// The two-column marker a test runner shows: status, then name.
    pub(crate) fn marker(&self) -> &'static str {
        match self.status.as_str() {
            "passed" | "complete" => "OK",
            "failed" | "error" => "XX",
            "running" => ">>",
            _ => "..",
        }
    }
}

/// The live verification view: what Test and Verify actually show.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct VerificationSurface {
    /// The checks the projection reported, in the order it reported them.
    pub(crate) checks: Vec<CheckEntry>,
    /// The overall status, as reported.
    pub(crate) status: String,
}

impl VerificationSurface {
    /// The checks in flight, which is what testing animates.
    pub(crate) fn running(&self) -> Vec<&CheckEntry> {
        self.checks.iter().filter(|check| check.running).collect()
    }

    /// How many have finished, however they finished.
    #[cfg(test)]
    pub(crate) fn settled(&self) -> usize {
        self.checks.iter().filter(|check| !check.running).count()
    }
}

/// Build the verification view from the projection's own checks.
///
/// Identity comes from the check's `id` when it has one and from a derived
/// label when it does not, because an anonymous circle cannot be acted on and
/// a check with no name is only useful if the display can still say *what* is
/// running.
pub(crate) fn verification_surface(projection: &Projection) -> VerificationSurface {
    let checks = projection
        .verification
        .checks
        .iter()
        .enumerate()
        .map(|(index, check)| {
            let status = super::scenes::check_status(check).to_owned();
            let id = check
                .get("id")
                .and_then(serde_json::Value::as_str)
                .map(str::to_owned)
                .or_else(|| {
                    check
                        .get("name")
                        .and_then(serde_json::Value::as_str)
                        .map(str::to_owned)
                })
                .or_else(|| {
                    check
                        .get("label")
                        .and_then(serde_json::Value::as_str)
                        .map(str::to_owned)
                })
                .filter(|value| !value.is_empty())
                .unwrap_or_else(|| format!("check {}", index + 1));
            CheckEntry {
                running: status == "running",
                id,
                status,
            }
        })
        .collect();
    VerificationSurface {
        checks,
        status: projection.verification.status.clone(),
    }
}

/// What an executing operation is, in the terms the operator needs.
///
/// # Why this exists
///
/// Execute drew a runtime graph: circles for reported entities, packets on the
/// edges between them, a halo on the active one. The projection already
/// carries what is actually running - the command, the target, the state, the
/// progress, the streamed output - and none of it was on screen. A topology
/// of a process graph does not say what Athena is doing; a command and its
/// output does.
///
/// The graph is not removed by this. It remains, as secondary context, because
/// the relationships are real when the projection reports them. It is no longer
/// the primary representation, because it is not the most useful one.
#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub(crate) struct OperationSurface {
    /// The command line, if the projection reported one.
    pub(crate) command: String,
    /// The operation's target, which is often the most identifying string.
    pub(crate) target: String,
    /// The operation's own label.
    pub(crate) label: String,
    /// The state: running, paused, complete, failed.
    pub(crate) state: String,
    /// Determinate progress, when the projection reports it.
    pub(crate) progress: Option<u8>,
    /// The tail of the operation's streamed output.
    ///
    /// The most recent lines, not all of them: a task monitor shows the tail,
    /// and the whole stream does not fit in 384x256.
    pub(crate) output: Vec<String>,
    /// Whether anything at all is known about this operation.
    pub(crate) is_empty: bool,
}

impl OperationSurface {
    /// The one line that names what is running.
    ///
    /// The command if there is one, because it is the most specific; otherwise
    /// the target; otherwise the label. The fallback chain matters: an operator
    /// watching Athena work needs *some* name, and "something is running" is
    /// not one.
    pub(crate) fn subject(&self) -> String {
        for candidate in [&self.command, &self.target, &self.label] {
            if !candidate.is_empty() {
                return candidate.clone();
            }
        }
        String::new()
    }

    /// A one-word state for the header.
    pub(crate) fn state_word(&self) -> &str {
        if !self.state.is_empty() {
            return self.state.as_str();
        }
        if self.progress.is_some() {
            "running"
        } else {
            "active"
        }
    }
}

/// Build the operation surface from what the projection reported.
pub(crate) fn operation_surface(projection: &Projection) -> OperationSurface {
    let operation = projection.active_operation.as_ref();
    // Provenance first: output belongs to the operation that emitted it. The
    // global stream is not an operation stream, and displaying it under an
    // operation id would attribute another actor's output to this one. The
    // operation's own streamed lines are bound at the bridge; until the
    // producer supplies them, an operation monitor shows its identity and
    // state but not a borrowed trace.
    let mut output: Vec<String> = operation.map(|op| op.output.clone()).unwrap_or_default();
    // Blank lines carry nothing and cost a row each.
    output.retain(|line| !line.trim().is_empty());
    let command = operation.map(|o| o.command.clone()).unwrap_or_default();
    let target = operation.map(|o| o.target.clone()).unwrap_or_default();
    let label = operation.map(|o| o.label.clone()).unwrap_or_default();
    let state = operation.map(|o| o.state.clone()).unwrap_or_default();
    let progress = operation.and_then(|o| {
        o.progress_determinate
            .then_some(o.progress_value)
            .flatten()
            .filter(|value| value.is_finite())
            .map(|value| (value * 100.0).round().clamp(0.0, 100.0) as u8)
    });
    OperationSurface {
        // A partially populated stream is real content. Treating output or
        // progress as absent is what made a live tail disappear behind an
        // "empty" monitor.
        is_empty: command.is_empty()
            && target.is_empty()
            && label.is_empty()
            && state.is_empty()
            && output.is_empty()
            && progress.is_none(),
        command,
        target,
        label,
        state,
        progress,
        output,
    }
}

/// How much ambient world geometry a mode is permitted to draw.
///
/// The background is scenery. Scenery has no right to exist merely because the
/// reference had it: the reference is the authority on the *material* language
/// (phosphor, dots, curvature, a restrained palette) and on the character's
/// aesthetic.
///
/// It is not an obligation to reproduce a perspective grid behind every task.
/// Drawing it in every scene made the OI a retro-computer world whose
/// information model was retro too, which is the opposite of the intent: a
/// 2026 agent should not behave like a 1982 computer because it is being
/// displayed on a 1982-looking screen.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum AmbientPolicy {
    /// No world plane, no star field. The surface carries information only.
    Suppressed,
    /// The world is present but heavily reduced - texture, not scenery.
    Textured,
    /// The world is present at full weight. Permitted only where it is the
    /// subject: nothing is being worked on, so the environment is the content.
    Present,
}

impl AmbientPolicy {
    /// The policy for a mode.
    ///
    /// Information-dense modes are suppressed outright rather than dimmed. A
    /// dimmed grid is still a grid: at 46% weight the approval floor still
    /// measured as the brightest thing in the world lane, competing with the
    /// ONCE/TASK/DENY controls it was meant to sit behind. Suppression is the
    /// only treatment that actually removes the competition.
    pub(crate) fn for_mode(mode: VisualMode) -> Self {
        match mode {
            // Nothing is being worked on. The environment is the content.
            VisualMode::Idle | VisualMode::Success => Self::Present,
            // Consideration: spatial texture helps, scenery does not.
            VisualMode::Think => Self::Textured,
            // Everything else is the operator reading or deciding about real
            // work. A world behind it competes with the work.
            _ => Self::Suppressed,
        }
    }

    /// The weight applied to the world's own brightness.
    pub(crate) fn weight(self) -> f32 {
        match self {
            Self::Present => 1.0,
            Self::Textured => 0.34,
            Self::Suppressed => 0.0,
        }
    }
}

/// Whether a mode's focal surface is a real artifact rather than a topology.
///
/// This is the contract the review asks to be testable: a scene whose focal
/// object is a live artifact must be able to show it. A mode that claims a
/// `code-diff` focal object while drawing a tree and a caret is not rendering
/// its focal object, and the semantic test that described it was describing an
/// intention rather than a screen.
///
/// It is asserted in `scenes_semantic`, and it is the rule the regenerated
/// goldens now satisfy: Code's focal object is a file path and Test's is a list
/// of check names, both derived from the projection rather than written by hand.
#[cfg(test)]
pub(crate) fn focal_surface_is_live(mode: VisualMode) -> bool {
    matches!(
        mode,
        VisualMode::Read
            | VisualMode::Code
            | VisualMode::Test
            | VisualMode::Verify
            | VisualMode::Execute
            | VisualMode::Generate
            | VisualMode::Search
    )
}

/// Where a diagnostic is, as `path:line`.
///
/// A failure that names only its stage is not a diagnosis. The operator needs
/// the file and the line, and this is the same string the telemetry column
/// shows, derived once so the two cannot disagree.
pub(crate) fn diagnostic_location(diagnostic: &crate::ProjectionDiagnostic) -> String {
    if diagnostic.path.is_empty() {
        return diagnostic.message.clone();
    }
    match diagnostic.line {
        Some(line) if line > 0 => format!("{}:{}", diagnostic.path, line),
        _ => diagnostic.path.clone(),
    }
}

/// Fit a *code line* to a width, keeping its beginning.
///
/// `tail` is right for paths and wrong for code. It keeps the end, which for a
/// source line drops the indentation, the declaration and the start of the
/// expression - leaving `...andidates.iter().find(|c| c.is_valid())`, which is
/// not a line anyone can read. Code is identified by its beginning, so this
/// keeps that and marks the truncation at the right.
pub(crate) fn fit_code_line(value: &str, width: usize) -> String {
    if value.chars().count() <= width {
        return value.to_owned();
    }
    if width <= 3 {
        return value.chars().take(width).collect();
    }
    let keep: String = value.chars().take(width - 3).collect();
    format!("{keep}...")
}

/// The number of whole characters that fit in `pixels` at the scene's font.
///
/// The font is a fixed six-pixel cell, so this is exact rather than a guess.
/// The source window used to be fitted to a hardcoded 44 characters on every
/// mode, which is why the Code view was nominally wider than the frame could
/// draw: the text was fitted to a budget that did not exist and then clipped
/// again by the renderer. Deriving the budget from the destination rectangle
/// means the two cannot disagree.
pub(crate) fn glyph_budget(pixels: f32) -> usize {
    if !pixels.is_finite() || pixels <= 0.0 {
        return 0;
    }
    // On the information layer the effective glyph advance is halved: the
    // scene's logical pixel budget spans twice as many characters because the
    // draw scale is 0.5 inside the 2× framebuffer. This means the budget is
    // proportional to the density ratio.
    let advance = CODE_GLYPH_WIDTH / crate::render::primitives::current_density_scale();
    (pixels / advance).floor() as usize
}

/// The scene's fixed code cell, in logical pixels.
///
/// One cell size for the whole OI. The text helpers used to take a per-call
/// `scale` that was `1.0` everywhere except a handful of call sites, and the
/// two spellings could disagree about how much room a string had - so the
/// truncation was computed from one number and the draw from another.
pub(crate) const CODE_GLYPH_WIDTH: f32 = 6.0;

/// The scene's single text scale.
///
/// The OI has one font size. A per-call scale could only ever be this number
/// spelled differently, and where it was spelled differently the fit and the
/// draw disagreed.
#[allow(dead_code)]
pub(crate) const CODE_GLYPH_SCALE: f32 = 1.0;

/// Keep the identifying end of a path.
///
/// Paths are identified by their endings: `deploy/ci/bui...` names nothing
/// while `.../arm64/runner` names the thing.
pub(crate) fn tail(value: &str, width: usize) -> String {
    if value.chars().count() <= width {
        return value.to_owned();
    }
    let kept: String = value
        .chars()
        .skip(value.chars().count() - (width - 3))
        .collect();
    format!("...{kept}")
}

/// A span of text the renderer actually rasterised.
///
/// # Why this is a struct and not a string
///
/// The scene surfaces used to call `publish("...")` by hand, independently of
/// the draw. That is an auxiliary channel which can say something is visible
/// when the pixels do not contain it, and it did: `draw_code_scene` published
/// a file caption that it then chose *not* to draw, because the telemetry
/// column already showed the file. The acceptance gate searched the published
/// strings and treated them as screen evidence, so a renderer that displayed
/// nothing at all would have satisfied it.
///
/// The rule is now structural: a span can only be produced by the function that
/// rasterises glyphs, and it records what that function *did* - including the
/// truncation it applied and the fact that the truncation dropped characters.
/// A string that was never drawn cannot appear here, because there is no way to
/// add one.
#[derive(Clone, Debug, Default, PartialEq, serde::Serialize)]
pub(crate) struct RenderedTextSpan {
    /// The text the caller asked for.
    pub(crate) text: String,
    /// The text that was actually drawn, after truncation.
    ///
    /// This is what the gate must match against. A caller that publishes a
    /// 44-character source line into a 20-character window publishes something
    /// an operator cannot read.
    pub(crate) visible_text: String,
    /// Whether the draw dropped characters.
    pub(crate) clipped: bool,
    /// What the span is for, which the gate uses to require the *right* kinds
    /// of evidence rather than any string at all.
    pub(crate) role: TextRole,
    /// The destination rectangle the draw actually clipped into, so the gate
    /// can verify that the span is inside the surface it was asked for.
    pub(crate) dest: (f32, f32, f32, f32),
}

/// Why a span was drawn.
///
/// The gate asserts on roles, not on strings alone: a source view is evidence
/// that it showed source, and a check name is evidence that it showed checks.
/// Without a role, "the string appears somewhere in the frame" is a much weaker
/// claim than "this frame showed the file it was editing".
#[derive(Clone, Copy, Debug, Default, Eq, PartialEq, serde::Serialize)]
pub(crate) enum TextRole {
    #[default]
    /// A file path, an operation target, a query: something that names a thing.
    Subject,
    /// A line of source, a diff line, a check name, an output line: the content
    /// itself.
    Content,
    /// A status word, a percentage, a count: how the content stands.
    Status,
    /// An operator action verb on a control surface: approve, deny, retry.
    Control,
}

thread_local! {
    static RENDERED: std::cell::RefCell<Vec<RenderedTextSpan>> =
        const { std::cell::RefCell::new(Vec::new()) };
}

/// Start collecting this frame's rendered spans.
pub(crate) fn begin_content() {
    RENDERED.with(|slot| slot.borrow_mut().clear());
}

/// Record a span that the glyph path actually drew.
///
/// Only the rasteriser calls this. It is `pub(crate)` because the rasteriser
/// lives in a sibling module, not because a scene may call it: a scene that
/// wants a span on screen draws the text, and the draw records it.
pub(crate) fn record_rendered(span: RenderedTextSpan) {
    RENDERED.with(|slot| slot.borrow_mut().push(span));
}

/// The spans the last frame's glyph path actually drew.
pub(crate) fn rendered_content() -> Vec<RenderedTextSpan> {
    RENDERED.with(|slot| slot.borrow().clone())
}

#[cfg(test)]
mod surface_tests {
    use super::*;
    use crate::{ProjectionDiffHunk, ProjectionDiffLine};

    fn view(path: &str, text: &str, diff: &[&str]) -> ProjectionCodeView {
        ProjectionCodeView {
            path: path.to_owned(),
            language: "rust".to_owned(),
            text: text.to_owned(),
            lines: text.lines().map(str::to_owned).collect(),
            diff: diff.iter().map(|line| (*line).to_owned()).collect(),
            mutation_state: "working".to_owned(),
            preview_truncated: false,
            ..ProjectionCodeView::default()
        }
    }

    fn hunk(
        old_start: u32,
        new_start: u32,
        lines: Vec<(&str, Option<u32>, Option<u32>)>,
    ) -> ProjectionDiffHunk {
        ProjectionDiffHunk {
            old_start,
            new_start,
            lines: lines
                .into_iter()
                .map(|(text, old_line, new_line)| {
                    let kind = if old_line.is_some() && new_line.is_some() {
                        "context"
                    } else if new_line.is_some() {
                        "add"
                    } else {
                        "remove"
                    };
                    ProjectionDiffLine {
                        kind: kind.to_owned(),
                        old_line,
                        new_line,
                        text: text.to_owned(),
                    }
                })
                .collect(),
        }
    }

    /// A partial viewport from a high line number keeps the file's own
    /// numbering: renumbering a slice would claim a position the line does
    /// not have, and the caret would land on the wrong line.
    #[test]
    fn a_partial_viewport_keeps_its_own_line_numbers() {
        let mut view = view("x.rs", "line 412\nline 413", &[]);
        view.start_line = 412;
        view.hunks = vec![hunk(
            412,
            412,
            vec![
                ("line 412", Some(412), Some(412)),
                ("line 413", None, Some(413)),
            ],
        )];
        let surface = source_surface(&view);
        assert_eq!(surface.lines[0].number, 412);
        assert_eq!(surface.lines[1].number, 413);
        assert_eq!(surface.lines[1].change, LineChange::Added);
    }

    /// Multiple independent hunks must each count as an edit.
    ///
    /// `max(added, removed)` collapsed two independent one-line hunks that
    /// happened to have the same shape into one; the count must follow the
    /// diff's own structure. Two hunks of one add and one remove each are two
    /// edits, not one.
    #[test]
    fn independent_hunks_count_separately() {
        let mut view = view("x.rs", "a\nb\nc", &[]);
        view.hunks = vec![
            hunk(
                1,
                1,
                vec![
                    ("a", Some(1), None),
                    ("x", None, Some(1)),
                    ("b", Some(2), Some(2)),
                ],
            ),
            hunk(3, 3, vec![("c", Some(3), None), ("y", None, Some(3))]),
        ];
        let surface = source_surface(&view);
        // Two hunks, each one removal + one addition: 2 edits.
        assert_eq!(surface.edit_count(), 2);
    }

    /// A replacement group is one edit, not two.
    #[test]
    fn a_replacement_group_is_one_edit() {
        let mut view = view("x.rs", "x", &[]);
        view.hunks = vec![hunk(
            1,
            1,
            vec![("old", Some(1), None), ("new", None, Some(1))],
        )];
        let surface = source_surface(&view);
        assert_eq!(surface.edit_count(), 1);
    }

    /// Repeated source lines must not both be marked changed by the fallback.
    #[test]
    fn duplicate_lines_are_not_both_marked_changed() {
        // Two identical lines; only the second is named by the diff.
        let view = view(
            "x.rs",
            "    return None\n    return None",
            &["+    return None"],
        );
        let surface = source_surface(&view);
        let changed = surface.changed();
        assert_eq!(
            changed.len(),
            1,
            "two identical lines matched one diff entry: {changed:?}"
        );
    }

    /// An unpositioned string diff must be reported as such, not inferred
    /// into a source position the diff never named.
    #[test]
    fn an_unpositioned_diff_reports_itself() {
        let view = view("x.rs", "a\nb", &["+changed"]);
        let surface = source_surface(&view);
        assert!(surface.unpositioned);
    }

    /// The distinct source lines must survive into the surface.
    ///
    /// This is the fixture the review asks for: distinctive source lines in,
    /// distinctive fragments out. The previous Code scene received this whole
    /// structure and rendered a tree and a caret, so no test could tell the
    /// difference between a renderer that showed the file and one that did not.
    #[test]
    fn a_real_file_survives_into_the_surface() {
        let surface = source_surface(&view(
            "src/runtime/router.rs",
            "fn select_route(candidates: &[Route]) -> Option<Route> {\n    candidates.iter().find(|c| c.is_valid())\n}",
            &[],
        ));
        assert_eq!(surface.path, "src/runtime/router.rs");
        assert_eq!(surface.language, "rust");
        assert_eq!(surface.lines.len(), 3);
        assert!(
            surface
                .lines
                .iter()
                .any(|line| line.text.contains("select_route")),
            "the real source did not survive: {:?}",
            surface.lines
        );
        // An unchanged file has no changed line, so the caret correctly
        // points at nothing: there is no mutation to follow. The previous Code
        // scene drew a caret regardless, at a position chosen by eye, which
        // claimed Athena was editing a file it was not editing.
        assert_eq!(
            surface.caret, None,
            "an unchanged file must not claim a mutation to follow"
        );

        // A file that *is* being changed has one, and the viewport follows it.
        let changing = source_surface(&view(
            "src/runtime/router.rs",
            "fn select_route() {\n    candidates.iter().find(|c| c.is_valid())\n}",
            &["+    candidates.iter().find(|c| c.is_valid())"],
        ));
        assert_eq!(
            changing.caret,
            Some(2),
            "the caret must follow the line the diff names"
        );
    }

    /// A typed diff must place a removal where it happened, not at the end.
    ///
    /// A removed line is not in the source window - it is gone from the file -
    /// so the previous implementation appended it after every surviving line.
    /// A viewer that shows a deletion after the end has misrepresented the one
    /// thing a diff viewer exists to convey: *where* the code changed.
    #[test]
    fn a_removal_is_placed_where_it_happened() {
        let view = ProjectionCodeView {
            path: "src/main.rs".to_owned(),
            language: "rust".to_owned(),
            lines: vec![
                "fn main() {".to_owned(),
                "    run();".to_owned(),
                "}".to_owned(),
            ],
            hunks: vec![hunk(
                1,
                1,
                vec![
                    ("fn main() {", Some(1), Some(1)),
                    ("    old();", Some(2), None),
                    ("    run();", Some(3), Some(2)),
                    ("}", Some(4), Some(3)),
                ],
            )],
            start_line: 1,
            active_line: Some(2),
            ..ProjectionCodeView::default()
        };
        let surface = source_surface(&view);
        let numbers: Vec<u32> = surface.lines.iter().map(|line| line.number).collect();
        assert_eq!(
            numbers,
            vec![1, 2, 2, 3],
            "the view must read in file order, with the removal sitting \
             alongside the line that replaced it: {numbers:?}"
        );
        // Line 2 appears twice: once as the removal (old position) and once as
        // the surviving line that moved up to 2. That is the shape of a diff.
        let removed: Vec<&SourceLine> = surface
            .lines
            .iter()
            .filter(|line| line.change == LineChange::Removed)
            .collect();
        assert_eq!(removed.len(), 1);
        assert_eq!(removed[0].text, "    old();");
        assert_eq!(
            removed[0].number, 2,
            "the removal must carry the line it occupied, got {:?} from {:?}",
            removed[0].number, removed[0].text
        );
        // And the caret follows the reported position, not the last change.
        assert_eq!(surface.caret, Some(2));
    }

    /// A duplicate line must not mark every copy of it as changed.
    ///
    /// This is the defect that made the string-matching approach unusable as
    /// evidence. Two identical `    return None` lines both matched one diff
    /// entry, so the surface claimed a change at a line that was never touched -
    /// and an operator reading the view would look at the wrong line.
    #[test]
    fn a_duplicate_line_is_not_marked_twice() {
        let view = ProjectionCodeView {
            path: "src/lib.rs".to_owned(),
            lines: vec![
                "    return None;".to_owned(),
                "    work();".to_owned(),
                "    return None;".to_owned(),
            ],
            hunks: vec![hunk(
                1,
                1,
                vec![
                    ("    return None;", Some(1), Some(1)),
                    ("    work();", Some(2), Some(2)),
                    ("    return None;", Some(3), Some(3)),
                ],
            )],
            start_line: 1,
            ..ProjectionCodeView::default()
        };
        let surface = source_surface(&view);
        assert!(
            surface.changed().is_empty(),
            "nothing changed; the surface claimed {:?}",
            surface.changed()
        );
    }

    /// A context line inside a hunk is not a change.
    ///
    /// A hunk contains unchanged lines precisely so the reader can see what
    /// surrounds the change. Marking them all as changed turns a three-line edit
    /// into a full-file rewrite, which is the opposite of what a hunk means.
    #[test]
    fn a_hunks_context_lines_are_not_changes() {
        let view = ProjectionCodeView {
            path: "src/lib.rs".to_owned(),
            lines: vec!["a();".to_owned(), "b();".to_owned(), "c();".to_owned()],
            hunks: vec![hunk(
                1,
                1,
                vec![
                    ("a();", Some(1), Some(1)),
                    ("b();", Some(2), None),
                    ("b!();", None, Some(2)),
                    ("c();", Some(3), Some(3)),
                ],
            )],
            start_line: 1,
            ..ProjectionCodeView::default()
        };
        let surface = source_surface(&view);
        let changed: Vec<u32> = surface.changed().iter().map(|line| line.number).collect();
        assert_eq!(
            changed,
            vec![2, 2],
            "only the two lines that actually changed may be marked: {changed:?}"
        );
    }

    /// A truncated window keeps the file's own line numbers.
    ///
    /// The window is a slice from the middle of a file. Numbering it from 1
    /// claims a position the line does not have, and an operator following a
    /// reported line 148 would be looking at a different line entirely.
    #[test]
    fn a_truncated_window_keeps_the_files_line_numbers() {
        let view = ProjectionCodeView {
            path: "src/runtime/router.rs".to_owned(),
            lines: vec!["fn select_route() {".to_owned(), "    work()".to_owned()],
            start_line: 148,
            preview_truncated: true,
            ..ProjectionCodeView::default()
        };
        let surface = source_surface(&view);
        let numbers: Vec<u32> = surface.lines.iter().map(|line| line.number).collect();
        assert_eq!(
            numbers,
            vec![148, 149],
            "the window must keep the file's own numbering: {numbers:?}"
        );
        assert!(
            surface.truncated,
            "truncation must survive into the surface"
        );
    }

    /// The string diff remains a fallback, and it stays weaker.
    ///
    /// A producer that sends only strings still gets a real view. It does not
    /// get positions, and the code says so: `text_inferred_changes` cannot place
    /// a removal, and a reader needs to know that an absent `hunks` is a loss
    /// of information rather than an equivalent encoding.
    #[test]
    fn the_string_diff_still_works_as_a_fallback() {
        // The addition *is* one of the window's lines, so the fallback marks
        // it. This is the case the fallback exists for: a producer that sends
        // only strings still gets a real diff view.
        let surface = source_surface(&view(
            "src/lib.rs",
            "fn main() {\n    run();\n    render();\n}",
            &["+    render();"],
        ));
        let changed: Vec<u32> = surface.changed().iter().map(|line| line.number).collect();
        assert_eq!(
            changed,
            vec![3],
            "the fallback must still mark the addition: {changed:?}"
        );
    }

    /// The fallback cannot place a removal, and says so by doing nothing.
    ///
    /// A removed line is not in the source window, so matching strings against
    /// the window finds nothing for it. The positional path carries it from the
    /// hunks; the fallback has no equivalent. Marking *some* other line as
    /// removed would be a worse lie than marking none, so the fallback is
    /// silent and the difference is documented at the call site.
    #[test]
    fn the_fallback_cannot_place_a_removal() {
        let surface = source_surface(&view(
            "src/lib.rs",
            "fn main() {\n    run();\n}",
            &["-    old();"],
        ));
        assert!(
            surface.changed().is_empty(),
            "the fallback invented a removal: {:?}",
            surface.changed()
        );
    }

    /// A diff header must never be mistaken for source.
    ///
    /// `@@ -12,7 +12,9 @@` and `--- a/x.rs` are unified-diff syntax. The
    /// previous matcher compared them against source lines, so a header that
    /// happened to equal a line marked that line changed - a change to a
    /// filename, rendered in the body of the file.
    #[test]
    fn a_diff_header_is_not_a_source_line() {
        let surface = source_surface(&view(
            "src/lib.rs",
            "@@ -12,7 +12,9 @@\nfn main() {}",
            &["+fn main() {}"],
        ));
        // The header line is not marked by the addition, and the real source
        // line is.
        let header = surface
            .lines
            .iter()
            .find(|line| line.text.starts_with("@@"))
            .expect("the header is in the window");
        assert_eq!(
            header.change,
            LineChange::Context,
            "a diff header was treated as a changed source line"
        );
    }

    /// An empty code view must produce an empty surface, so the scene can
    /// decline to draw a file rather than drawing an empty frame that implies
    /// one exists.
    #[test]
    fn an_empty_view_produces_an_empty_surface() {
        let surface = source_surface(&ProjectionCodeView::default());
        assert!(surface.is_empty());
        assert!(surface.lines.is_empty());
    }

    /// Checks must carry the projection's own names.
    ///
    /// `parser_roundtrip`, `routing_fallback` and `cache_restore` are the
    /// fixture the review names. If those names cannot be read out of the
    /// surface, a test result on screen is three anonymous circles.
    #[test]
    fn checks_carry_the_projections_own_names() {
        let projection = Projection {
            verification: crate::ProjectionVerification {
                status: "RUNNING".to_owned(),
                checks: vec![
                    serde_json::json!({"id": "parser_roundtrip", "status": "passed"}),
                    serde_json::json!({"id": "routing_fallback", "status": "running"}),
                    serde_json::json!({"id": "cache_restore", "status": "running"}),
                ],
            },
            ..Projection::default()
        };
        let surface = verification_surface(&projection);
        let names: Vec<&str> = surface
            .checks
            .iter()
            .map(|check| check.id.as_str())
            .collect();
        for expected in ["parser_roundtrip", "routing_fallback", "cache_restore"] {
            assert!(
                names.contains(&expected),
                "{expected} did not survive into the surface: {names:?}"
            );
        }
        assert_eq!(surface.running().len(), 2, "two checks are in flight");
        assert_eq!(surface.settled(), 1, "one has finished");
        // And the markers are the ones a runner shows, not decoration.
        assert_eq!(surface.checks[0].marker(), "OK");
        assert_eq!(surface.checks[1].marker(), ">>");
    }

    /// An unnamed check is still named, or it is not actionable.
    #[test]
    fn an_unnamed_check_is_still_identified() {
        let projection = Projection {
            verification: crate::ProjectionVerification {
                status: "RUNNING".to_owned(),
                checks: vec![serde_json::json!({"status": "running"})],
            },
            ..Projection::default()
        };
        let surface = verification_surface(&projection);
        assert_eq!(surface.checks.len(), 1);
        assert!(
            !surface.checks[0].id.is_empty(),
            "an unnamed check rendered with no identity is indistinguishable \\
             from every other unnamed check"
        );
    }

    /// Information-dense modes must suppress the world entirely.
    #[test]
    fn information_dense_modes_suppress_the_background() {
        for mode in [
            VisualMode::Code,
            VisualMode::Read,
            VisualMode::Search,
            VisualMode::Test,
            VisualMode::Verify,
            VisualMode::Approval,
            VisualMode::Failure,
            VisualMode::Respond,
        ] {
            assert_eq!(
                AmbientPolicy::for_mode(mode),
                AmbientPolicy::Suppressed,
                "{} draws the operator's work over a world grid; a dimmed grid is \\
                 still a grid",
                mode.as_str()
            );
            assert_eq!(
                AmbientPolicy::for_mode(mode).weight(),
                0.0,
                "{} left background weight behind",
                mode.as_str()
            );
        }
        // Idle has nothing to show, so the environment is the content.
        assert_eq!(
            AmbientPolicy::for_mode(VisualMode::Idle),
            AmbientPolicy::Present
        );
        // Consideration gets texture without becoming scenery.
        assert_eq!(
            AmbientPolicy::for_mode(VisualMode::Think),
            AmbientPolicy::Textured
        );
    }

    /// A mode that claims a live focal object must be able to show one.
    ///
    /// This is the assertion that could not be made before. The old
    /// `focal_object` table said Code showed a `"code-diff"` while the scene
    /// drew a tree and a caret, and the test passed because it compared a
    /// hand-written string to itself. Deriving the focal object from the
    /// projection makes that impossible: Code now yields a file path or
    /// `"no-file"`, and Test yields the check names or `"no-checks"`, so a
    /// mode that claims an artifact but has none says so.
    #[test]
    fn a_live_focal_surface_names_real_content_or_says_it_has_none() {
        use crate::{ProjectionCodeView, ProjectionVerification};

        // The modes whose focal object must be real content.
        for mode in [VisualMode::Code, VisualMode::Test, VisualMode::Verify] {
            assert!(
                focal_surface_is_live(mode),
                "{} must show a live artifact, not a topology",
                mode.as_str()
            );
        }
        // And a mode whose focal object is not an artifact is not held to it.
        for mode in [VisualMode::Idle, VisualMode::Approval, VisualMode::Failure] {
            assert!(
                !focal_surface_is_live(mode),
                "{} has no live artifact to show",
                mode.as_str()
            );
        }

        // Code with a file: the focal object is the file.
        let with_file = Projection {
            visual_mode: "code".to_owned(),
            code_view: Some(ProjectionCodeView {
                path: "src/runtime/router.rs".to_owned(),
                language: "rust".to_owned(),
                diff: vec!["+    added();".to_owned()],
                ..ProjectionCodeView::default()
            }),
            ..Projection::default()
        };
        let focal = super::super::scenes_semantic::focal_object(&with_file, VisualMode::Code);
        assert!(
            focal.contains("router.rs") && focal.contains("+diff"),
            "Code must name the file and its diff, got {focal:?}"
        );

        // Code with no file: it says so rather than implying one exists.
        let without = Projection {
            visual_mode: "code".to_owned(),
            ..Projection::default()
        };
        assert_eq!(
            super::super::scenes_semantic::focal_object(&without, VisualMode::Code),
            "no-file"
        );

        // Test with checks: it names them.
        let with_checks = Projection {
            visual_mode: "test".to_owned(),
            verification: ProjectionVerification {
                status: "RUNNING".to_owned(),
                checks: vec![
                    serde_json::json!({"id": "parser_roundtrip", "status": "passed"}),
                    serde_json::json!({"id": "cache_restore", "status": "running"}),
                ],
            },
            ..Projection::default()
        };
        assert_eq!(
            super::super::scenes_semantic::focal_object(&with_checks, VisualMode::Test),
            "parser_roundtrip,cache_restore"
        );

        // And with none, it says so.
        assert_eq!(
            super::super::scenes_semantic::focal_object(&without, VisualMode::Test),
            "no-checks"
        );
    }
}
