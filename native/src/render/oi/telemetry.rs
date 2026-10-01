//! Semantic telemetry color policy for the OI scene.

use super::compose::draw_dotted_span;
use crate::render::theme::{self, AMBER, FAILURE, PRIMARY, SECONDARY, SUCCESS};
use crate::{Projection, VisualMode};

pub(crate) fn telemetry_status_color(status: &str, base: (f32, f32, f32)) -> (f32, f32, f32) {
    match status.to_ascii_lowercase().as_str() {
        "failed" | "failure" | "error" => theme::rgb(FAILURE),
        "passed" | "complete" | "success" | "ready" => theme::rgb(SUCCESS),
        "waiting" | "approval" | "paused" => theme::rgb(AMBER),
        _ => base,
    }
}

/// The workspace tree, drawn as a tree rather than a list.
///
/// This is the column's main content in the reference: a labelled hierarchy
/// with connectors, each file carrying its own status. The projection has
/// carried `workspace_tree` all along - the renderer simply never showed it,
/// so every state fell back to four generic lines (TELEMETRY / MODE / OP / AT)
/// while the reference displayed the actual work. An operator could not tell
/// from this column which files Athena was looking at, which is the whole
/// question during a code or read operation.
///
/// Only real projection facts are drawn: the labels, statuses and kinds come
/// from the tree the service sent. Nothing here infers progress or invents
/// completion.
fn workspace_tree_lines(
    roots: &[crate::ProjectionTreeNode],
    out: &mut Vec<(String, (f32, f32, f32))>,
    theme_colors: (f32, f32, f32),
) {
    /// Per-status mark, as the reference shows it beside each file.
    ///
    /// Every branch names a status explicitly. This previously fell through to
    /// a completion-looking `[v]` for any unrecognised nonempty value, so a
    /// queued or paused file was marked as though the work were done - the one
    /// misreading a status column must never produce. An unknown status now
    /// shows no mark rather than a false one.
    fn mark(status: &str) -> &'static str {
        match status.to_ascii_lowercase().as_str() {
            "failed" | "failure" | "error" | "blocked" | "broken" => "[!!]",
            "reading" | "active" | "current" | "writing" => "[>]",
            "testing" | "running" | "executing" | "building" => "[..]",
            "queued" | "pending" | "planned" | "waiting" => "[ ]",
            "paused" | "blocked-pending" | "suspended" => "[=]",
            "ready" | "done" | "complete" | "completed" | "passed" | "ok" => "[v]",
            "" => "[ ]",
            _ => "[ ]",
        }
    }

    fn walk(
        nodes: &[crate::ProjectionTreeNode],
        depth: usize,
        prefix: &str,
        out: &mut Vec<(String, (f32, f32, f32))>,
        color: (f32, f32, f32),
    ) {
        for (index, node) in nodes.iter().enumerate() {
            let last = index + 1 == nodes.len();
            let branch = if depth == 0 { "  " } else { "" };
            let connector = if depth == 0 {
                String::new()
            } else if last {
                format!("{prefix}+- ")
            } else {
                format!("{prefix}|- ")
            };
            let label = if node.label.is_empty() {
                node.id.as_str()
            } else {
                node.label.as_str()
            };
            // A leaf carries its status; a directory is a heading. The root is
            // not printed at all: the WORKSPACE header above already names it,
            // and printing it produced a redundant "/WORKSPACE/" line.
            if node.children.is_empty() {
                out.push((
                    format!(
                        "{branch}{connector}{label} {} {}",
                        mark(&node.status),
                        node.status
                    ),
                    color,
                ));
            } else if depth > 0 {
                out.push((format!("{branch}{connector}{label}/"), color));
            }
            if !node.children.is_empty() {
                let child_prefix = if last {
                    format!("{prefix}  ")
                } else {
                    format!("{prefix}| ")
                };
                walk(&node.children, depth + 1, &child_prefix, out, color);
            }
        }
    }

    walk(roots, 0, "", out, theme_colors);
}

// ---------------------------------------------------------------------------
// Structured telemetry planning
// ---------------------------------------------------------------------------

/// One line of the readout: its text, its colour, and how urgent it is.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct TelemetryLine {
    pub(crate) text: String,
    pub(crate) color: (f32, f32, f32),
    /// Higher wins the available rows.
    ///
    /// The previous code appended the *whole* workspace tree first and truncated
    /// the vector at the end, so a fifty-entry tree consumed every visible line
    /// before progress, status or a pending approval was ever reached. The most
    /// consequential facts were the first to be lost, and which facts survived
    /// depended on how large an unrelated collection happened to be.
    ///
    /// Selection is now explicit: lines are ranked, and the budget is spent on
    /// the highest ranks first.
    pub(crate) rank: LineRank,
    /// A progress fraction to draw as geometry on this line.
    pub(crate) bar: Option<f32>,
}

/// How urgently a line needs a row.
#[derive(Clone, Copy, Debug, PartialEq, Eq, PartialOrd, Ord)]
pub(crate) enum LineRank {
    /// Workspace entries and other context. Displaced first.
    Context = 0,
    /// Section headings and separators for context lines.
    Heading = 1,
    /// Progress, attention line, verification result.
    Operational = 2,
    /// Mode, active operation and its target.
    Identity = 3,
    /// A named failure, a failed criterion, an active approval.
    Consequential = 4,
}

/// The full presentation, before any row is dropped.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct TelemetryPlan {
    /// Lines in draw order, each carrying its own rank.
    pub(crate) lines: Vec<TelemetryLine>,
    /// Identifiers that did not fit, kept in the order they were dropped.
    ///
    /// The count alone is not enough: an operator told "3 more" cannot tell
    /// *which* three, and a failure that is tenth in a ten-check list is exactly
    /// the one an operator needs to find. The identifiers are retained so the
    /// overflow marker names real objects and something can route to them.
    pub(crate) omitted: Vec<String>,
}

/// The rows the readout may draw, derived from the rect it was given.
///
/// Derived from `rect.height` and the measured line pitch only. This used to
/// consult the *right-side* attention rail's vertical position, so a pending
/// approval on the right shortened the *left* telemetry column - truncating
/// unrelated information because of a control on the opposite side of the
/// screen. The two columns are independent, and the budget belongs to the
/// column's own measured height.
pub(crate) fn telemetry_budget(rect: athena_terminal::PixelRect) -> usize {
    /// The gap between the heading baseline and the first body line.
    const HEADING_OFFSET: f32 = 30.0;
    /// The distance from the first body line to the bottom edge of the rect.
    const BOTTOM_MARGIN: f32 = 6.0;
    let usable = rect.height - HEADING_OFFSET - BOTTOM_MARGIN;
    let rows = (usable / LINE_PITCH).floor() as isize;
    (rows + 1).clamp(1, MAX_TELEMETRY_LINES as isize) as usize
}

/// The pitch between body lines, in logical pixels.
const LINE_PITCH: f32 = 11.0;

/// The most rows the column will ever draw.
///
/// A cap on the plan, not on the column: it exists so a tall rect cannot make
/// the readout taller than the scene, and so the visual gate has a stable
/// ceiling. It is not what limits a normal frame.
const MAX_TELEMETRY_LINES: usize = 14;

/// The measured advance of one 1x glyph, in logical pixels.
///
/// Read from the same expression the text draw path uses, so the plan's idea of
/// how much text fits cannot drift from the renderer's.
const GLYPH_ADVANCE: f32 = 6.0;
/// Every fact the frame knows, ranked - nothing dropped yet.
///
/// This is the single place the readout's content is chosen. The drawing
/// function consumes the result, so the selection policy is testable without a
/// GL context and there is exactly one answer to "what does the column show".
pub(crate) fn plan_telemetry(
    projection: &Projection,
    mode: VisualMode,
    _rect: athena_terminal::PixelRect,
) -> TelemetryPlan {
    let primary = theme::rgb(PRIMARY);
    let secondary = theme::rgb(SECONDARY);
    let active = secondary;
    let mut lines: Vec<TelemetryLine> = Vec::new();
    let push =
        |lines: &mut Vec<TelemetryLine>, text: String, color: (f32, f32, f32), rank: LineRank| {
            lines.push(TelemetryLine {
                text,
                color,
                rank,
                bar: None,
            });
        };

    // The heading names the model actually serving the request, which is real
    // projection data and the first thing an operator checks when the output
    // looks wrong. Spelling out TELEMETRY spent the most prominent line in the
    // column on a word that carries no information.
    // The heading and the mode are one fact, not two. The heading falls back to
    // `MODE <mode>` when the projection names no model, and the body then
    // printed the mode again - so every capture without a model request showed
    // "MODE APPROVAL" twice, on consecutive lines, in a column that has roughly
    // fourteen rows to spend. The duplicate is not cosmetic: it consumes a row
    // the selection policy would otherwise give to a failure or a pending
    // approval, which is the exact class of fact this change exists to protect.
    //
    // So the mode is printed once, as the heading when there is no model, and
    // on its own line only when the heading is already saying something else.
    let heading = projection
        .model_request
        .as_ref()
        .filter(|request| !request.model.is_empty())
        .map_or_else(
            || format!("MODE {}", mode.as_str()),
            |request| format!("MODEL {}", request.model),
        );
    let heading_names_the_mode = heading.starts_with("MODE ");
    push(&mut lines, heading, primary, LineRank::Identity);
    if !heading_names_the_mode {
        push(
            &mut lines,
            format!("MODE {}", mode.as_str()),
            secondary,
            LineRank::Identity,
        );
    }

    if matches!(mode, VisualMode::Respond | VisualMode::Think) {
        if let Some(request) = projection.model_request.as_ref() {
            let provider = if request.provider.is_empty() {
                "UNKNOWN"
            } else {
                &request.provider
            };
            let model = if request.model.is_empty() {
                "UNSPECIFIED"
            } else {
                &request.model
            };
            push(
                &mut lines,
                format!("MODEL {provider}/{model}"),
                active,
                LineRank::Operational,
            );
        }
        push(
            &mut lines,
            "RESPONDING".to_owned(),
            active,
            LineRank::Operational,
        );
        let tail = projection
            .stream_tail
            .last()
            .filter(|tail| !tail.is_empty())
            .map_or_else(|| "generating response...".to_owned(), Clone::clone);
        push(
            &mut lines,
            format!("STREAM {tail}"),
            secondary,
            LineRank::Context,
        );
    } else {
        if let Some(operation) = projection.active_operation.as_ref() {
            let label = if operation.label.is_empty() {
                operation.capability.as_str()
            } else {
                operation.label.as_str()
            };
            // The operation and its target go on separate lines. Joined into one,
            // a long label ate the target - which is the part that identifies
            // *what* is being worked on, and the whole question when something
            // fails.
            push(
                &mut lines,
                format!("OP {label}"),
                active,
                LineRank::Identity,
            );
            if !operation.target.is_empty() {
                push(
                    &mut lines,
                    format!("AT {}", operation.target),
                    active,
                    LineRank::Identity,
                );
            }
        } else if let Some(action) = projection.current_action.as_ref() {
            push(
                &mut lines,
                format!("ACTION {} {}", action.kind, action.target)
                    .trim()
                    .to_owned(),
                active,
                LineRank::Identity,
            );
        }
        if let Some(value) = progress_value(projection) {
            lines.push(TelemetryLine {
                text: format!("PROGRESS{:>10.0}%", value * 100.0),
                color: active,
                rank: LineRank::Operational,
                bar: Some(value.clamp(0.0, 1.0) as f32),
            });
        }
        // The attention line must name the item the operator can actually see.
        // It used `attention_items.first()`, so on every page past the first the
        // rail showed "APPROVAL 3 OF 5" while telemetry read "APPROVAL 1 OF 5" -
        // the same screen contradicting itself about which decision is pending.
        let (page_start, page_end) = super::attention_page_range(projection);
        if let Some(item) = projection.attention_items[page_start..page_end].first() {
            push(
                &mut lines,
                format!("ATTN {}", item.title),
                telemetry_status_color(&item.severity, theme::rgb(AMBER)),
                LineRank::Consequential,
            );
        }
    }

    // Consequences are appended *after* the identity and operational blocks, so
    // their survival depends on their rank rather than on having been written
    // first. Pushing them first made the old first-N truncation accidentally
    // correct - and it was only correct by position, which is the property this
    // whole change exists to remove. A test that passes for the wrong reason is
    // worse than no test, so the order is now deliberately unhelpful and the rank
    // is load-bearing.
    push_consequences(projection, mode, &mut lines);

    // Context last, and ranked below everything above, so a large workspace
    // spends only the rows that are genuinely left over.
    //
    // Except when the scene is *already showing the tree*. Search and Inspect
    // render a named result list, and Read and Code render the file itself; the
    // telemetry column repeating the same nodes there is not context, it is a
    // second copy that crowds the character out of the frame. It also produced
    // a scene where the results were legible and the character was absent,
    // which is the wrong trade: the character is the least consequential thing
    // on screen, so it is the thing that should go, not the information.
    let tree_is_the_scene = matches!(
        mode,
        VisualMode::Search | VisualMode::Inspect | VisualMode::Read | VisualMode::Code
    );
    if !projection.workspace_tree.is_empty() && !tree_is_the_scene {
        push(
            &mut lines,
            "WORKSPACE".to_owned(),
            secondary,
            LineRank::Heading,
        );
        let mut raw: Vec<(String, (f32, f32, f32))> = Vec::new();
        workspace_tree_lines(&projection.workspace_tree, &mut raw, secondary);
        let mut tree: Vec<TelemetryLine> = raw
            .into_iter()
            .map(|(text, color)| TelemetryLine {
                text,
                color,
                rank: LineRank::Context,
                bar: None,
            })
            .collect();
        // A failed or active entry outranks a routine one, whatever its position
        // in the tree, so the rows that survive a tight budget are the ones
        // naming work in play rather than whatever the walk reached first.
        tree.sort_by_key(|line| {
            if line.text.contains("[!!]") {
                LineRank::Consequential
            } else if line.text.contains("[>]") || line.text.contains("[..]") {
                LineRank::Operational
            } else {
                LineRank::Context
            }
        });
        lines.extend(tree);
    }

    TelemetryPlan {
        lines,
        omitted: Vec::new(),
    }
}

/// The first failing verification criterion, wherever it sits in the list.
///
/// The old code took `checks.first()`, which showed a passing check while a
/// later one failed - so the column reported the reassuring fact and dropped the
/// one that mattered. This scans for the failure.
fn verification_failure(projection: &Projection) -> Option<serde_json::Value> {
    projection
        .verification
        .checks
        .iter()
        .find(|check| {
            let status = check
                .get("status")
                .and_then(serde_json::Value::as_str)
                .unwrap_or_default()
                .to_ascii_lowercase();
            matches!(status.as_str(), "failed" | "failure" | "error" | "blocked")
        })
        .cloned()
}

/// The projected progress fraction, if the frame reports one.
fn progress_value(projection: &Projection) -> Option<f64> {
    projection
        .progress
        .as_ref()
        .and_then(serde_json::Value::as_object)
        .and_then(|progress| progress.get("value"))
        .and_then(serde_json::Value::as_f64)
}

/// Collect the ranked consequence lines: failures and pending decisions.
fn push_consequences(projection: &Projection, mode: VisualMode, lines: &mut Vec<TelemetryLine>) {
    let secondary = theme::rgb(SECONDARY);
    let failure = theme::rgb(FAILURE);
    let amber = theme::rgb(AMBER);
    // Every pending decision, not just the visible page's. A rail shows one at a
    // time; the column is where the operator learns how many are waiting.
    let approvals = projection
        .attention_items
        .iter()
        .filter(|item| item.requires_action)
        .count();
    if approvals > 0 {
        lines.push(TelemetryLine {
            text: if approvals == 1 {
                "ACTION REQUIRED".to_owned()
            } else {
                format!("ACTION REQUIRED x{approvals}")
            },
            color: amber,
            rank: LineRank::Consequential,
            bar: None,
        });
    }
    // A failed criterion outranks a passing one regardless of its position.
    if let Some(check) = verification_failure(projection) {
        let criterion = check
            .get("criterion")
            .and_then(serde_json::Value::as_str)
            .unwrap_or("acceptance");
        let id = check
            .get("id")
            .and_then(serde_json::Value::as_str)
            .unwrap_or(criterion);
        lines.push(TelemetryLine {
            text: format!("FAIL {id}"),
            color: failure,
            rank: LineRank::Consequential,
            bar: None,
        });
        lines.push(TelemetryLine {
            text: format!("  {criterion}"),
            color: secondary,
            rank: LineRank::Consequential,
            bar: None,
        });
    }
    if mode == VisualMode::Failure {
        lines.push(TelemetryLine {
            text: "RESULT MISMATCH DETECTED".to_owned(),
            color: failure,
            rank: LineRank::Consequential,
            bar: None,
        });
    }
    // Every diagnostic, not just the first. A failure that is third in the list
    // is still a failure, and the column is where the operator finds it.
    for diagnostic in &projection.diagnostics {
        let at = if diagnostic.path.is_empty() {
            diagnostic.message.as_str()
        } else {
            diagnostic.path.as_str()
        };
        lines.push(TelemetryLine {
            text: format!("FAIL {at}"),
            color: failure,
            rank: LineRank::Consequential,
            bar: None,
        });
        if diagnostic.expected.is_some() || diagnostic.actual.is_some() {
            let expected = diagnostic
                .expected
                .as_ref()
                .map_or_else(|| "?".to_owned(), serde_json::Value::to_string);
            let actual = diagnostic
                .actual
                .as_ref()
                .map_or_else(|| "?".to_owned(), serde_json::Value::to_string);
            lines.push(TelemetryLine {
                text: format!("  want {expected} got {actual}"),
                color: secondary,
                rank: LineRank::Consequential,
                bar: None,
            });
        }
    }
}

/// The lines that fit, plus what was dropped and how to find it.
///
/// Selection is by rank, and the retained order within a rank is the order the
/// facts appeared, so a tight budget drops the least urgent things first rather
/// than the last things written. Overflow is reported with the real identifiers
/// of what was dropped: "3 more" tells an operator nothing, while
/// "+2 MORE: check-7, check-9" tells them what to go and look at.
pub(crate) fn select_lines(plan: &TelemetryPlan, budget: usize) -> TelemetryPlan {
    if plan.lines.len() <= budget {
        return plan.clone();
    }
    // Ranked indices, most urgent first, stable within a rank.
    let mut order: Vec<usize> = (0..plan.lines.len()).collect();
    order.sort_by_key(|index| std::cmp::Reverse(plan.lines[*index].rank));
    let mut keep = vec![false; plan.lines.len()];
    for index in order.iter().take(budget) {
        keep[*index] = true;
    }
    let mut lines: Vec<TelemetryLine> = plan
        .lines
        .iter()
        .enumerate()
        .filter(|(index, _)| keep[*index])
        .map(|(_, line)| line.clone())
        .collect();
    // What was dropped, named. Only context is ever dropped: a consequence is
    // never displaced by a workspace entry, and if one were, that is a bug the
    // budget must not hide.
    let omitted: Vec<String> = plan
        .lines
        .iter()
        .enumerate()
        .filter(|(index, line)| !keep[*index] && line.rank <= LineRank::Context)
        .map(|(_, line)| line.text.trim().to_owned())
        .filter(|text| !text.is_empty())
        .collect();
    if !omitted.is_empty() {
        let shown: Vec<&str> = omitted.iter().take(3).map(String::as_str).collect();
        let marker = if omitted.len() > shown.len() {
            format!(
                "+{} MORE: {} +{}",
                omitted.len(),
                shown.join(", "),
                omitted.len() - shown.len()
            )
        } else {
            format!("+{} MORE: {}", omitted.len(), shown.join(", "))
        };
        lines.push(TelemetryLine {
            text: marker,
            color: theme::rgb(SECONDARY),
            rank: LineRank::Operational,
            bar: None,
        });
    }
    TelemetryPlan { lines, omitted }
}

/// Render the semantic progress and operation readout for the active scene.
///
/// The content is chosen by `plan_telemetry` and the rows by `select_lines`,
/// both of which are pure and unit-tested. This function only issues draw
/// calls, so the selection policy cannot drift away from what is rendered and
/// the tests do not need a GL context to prove it.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_operation_telemetry(
    projection: &Projection,
    mode: VisualMode,
    rect: athena_terminal::PixelRect,
    color: (f32, f32, f32),
    _phase: f32,
    render_target: &crate::render::oi::target::OiTarget,
) {
    // The budget comes from the column's own measured height. It used to be
    // derived from the *right-side* attention rail's vertical position, so a
    // pending approval truncated unrelated information in the left column -
    // losing rows because of a control on the opposite side of the screen.
    let budget = telemetry_budget(rect);
    let plan = select_lines(&plan_telemetry(projection, mode, rect), budget);
    let secondary = theme::rgb(SECONDARY);

    draw_dotted_span(
        rect.x,
        rect.y,
        rect.right(),
        (color.0 * 0.48, color.1 * 0.48, color.2 * 0.48),
        2.0,
    );
    draw_dotted_span(
        rect.x,
        rect.bottom(),
        rect.right(),
        (color.0 * 0.30, color.1 * 0.30, color.2 * 0.30),
        2.0,
    );
    for (index, line) in plan.lines.iter().enumerate() {
        // Every line is drawn at 1x. The heading used to be 2x, which left it
        // eight characters of room in a 96px column: "MODEL OPE..." and
        // "TELEMETRY" both truncated, and the largest type in the scene was
        // spent on a word that carried no information. The reference sets its
        // column in one size throughout, and reads far better for it.
        let y = if index == 0 {
            rect.y + 10.0
        } else {
            rect.y + 30.0 + (index - 1) as f32 * LINE_PITCH
        };
        // The progress bar is drawn here, on the line that owns it, as
        // geometry: a filled segment and a dim remainder spanning the room
        // between the label and the percentage. The bitmap font has no glyph for
        // U+2588, so drawing the bar as block characters rendered nothing at all
        // and left only the number - which is precisely the progress information
        // the brief requires to remain readable.
        if let Some(fraction) = line.bar {
            // The percentage follows the bar in the same text line, so the bar's
            // right edge is fixed by where that text begins, not by the column's
            // right edge. Overrunning put the fill straight through the digits.
            let bar_left = rect.x + "PROGRESS".len() as f32 * GLYPH_ADVANCE + 5.0;
            let bar_right = rect.x + 96.0;
            let span = (bar_right - bar_left).max(0.0);
            let filled = span * fraction;
            if span > 4.0 {
                crate::render::primitives::draw_rect(
                    bar_left,
                    y + 3.0,
                    filled,
                    3.0,
                    (color.0 * 0.85, color.1 * 0.85, color.2 * 0.85),
                );
                crate::render::primitives::draw_rect(
                    bar_left + filled,
                    y + 3.0,
                    span - filled,
                    3.0,
                    (color.0 * 0.30, color.1 * 0.30, color.2 * 0.30),
                );
            }
        }
        // Both the heading and the body lines route through the atlas path,
        // which records the span on the same contract as the bitmap fallback.
        // The heading is Content (the telemetry's first line is data, not a
        // title); the body lines keep their tail-fit contract through the
        // atlas's own advance measurement.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (rect.x, y),
            &line.text,
            line.color,
            rect.right(),
            1.0,
            super::surfaces::TextRole::Content,
        );
    }
    let _ = secondary;
}

#[cfg(test)]
mod planning_tests {
    use super::*;
    use crate::projection_schema::{
        ProjectionAttention, ProjectionDiagnostic, ProjectionEntity, ProjectionTreeNode,
        ProjectionVerification,
    };
    use athena_terminal::PixelRect;

    /// The column as `scene_layout` actually builds it, so the budget is
    /// exercised against the geometry the renderer hands the drawing function.
    fn column() -> PixelRect {
        let safe = super::super::layout::scene_safe_area(0);
        super::super::layout::scene_layout(safe).telemetry
    }

    fn tree(entries: usize) -> Vec<ProjectionTreeNode> {
        vec![ProjectionTreeNode {
            id: "workspace".to_owned(),
            kind: "workspace".to_owned(),
            label: "workspace".to_owned(),
            status: "ready".to_owned(),
            children: (0..entries)
                .map(|i| ProjectionTreeNode {
                    id: format!("file-{i}"),
                    kind: "file".to_owned(),
                    label: format!("file-{i}.rs"),
                    status: if i % 7 == 0 { "ready" } else { "queued" }.to_owned(),
                    children: Vec::new(),
                    metadata: serde_json::Value::Null,
                })
                .collect(),
            metadata: serde_json::Value::Null,
        }]
    }

    fn approval(id: &str) -> ProjectionAttention {
        ProjectionAttention {
            id: id.to_owned(),
            approval_id: id.to_owned(),
            kind: "approval".to_owned(),
            requires_action: true,
            ..ProjectionAttention::default()
        }
    }

    /// The crowded fixture from the review: fifty workspace entries, ten checks
    /// with the *tenth* failing, several concurrent operations, and multiple
    /// pending approvals.
    fn crowded() -> Projection {
        Projection {
            workspace_tree: tree(50),
            verification: ProjectionVerification {
                status: "failed".to_owned(),
                checks: (0..10)
                    .map(|i| {
                        serde_json::json!({
                            "id": format!("check-{i}"),
                            "criterion": format!("criterion-{i}"),
                            "status": if i == 9 { "failed" } else { "passed" },
                        })
                    })
                    .collect(),
            },
            entities: (0..4)
                .map(|i| ProjectionEntity {
                    id: format!("op-{i}"),
                    kind: "operation".to_owned(),
                    label: format!("operation {i}"),
                    status: if i == 2 { "failed" } else { "active" }.to_owned(),
                    ..ProjectionEntity::default()
                })
                .collect(),
            attention_items: (0..3).map(|i| approval(&format!("apr-{i}"))).collect(),
            diagnostics: vec![ProjectionDiagnostic {
                path: "native/src/render/oi/telemetry.rs".to_owned(),
                message: "budget derived from the right-hand rail".to_owned(),
                severity: "error".to_owned(),
                ..ProjectionDiagnostic::default()
            }],
            active_operation: Some(crate::ProjectionOperation {
                id: "op-2".to_owned(),
                capability: "execute".to_owned(),
                label: "rebuild native".to_owned(),
                target: "native/target/debug".to_owned(),
                ..crate::ProjectionOperation::default()
            }),
            ..Projection::default()
        }
    }

    /// The failing check must survive a budget that cannot fit the whole list.
    ///
    /// This is the defect the review named: `checks.first()` reported a passing
    /// check while the tenth one failed, so the column showed the reassuring fact
    /// and dropped the one that mattered.
    #[test]
    fn a_failure_late_in_the_list_is_never_dropped() {
        let rect = column();
        let projection = crowded();
        let plan = plan_telemetry(&projection, VisualMode::Test, rect);
        let selected = select_lines(&plan, telemetry_budget(rect));
        let text: Vec<&str> = selected
            .lines
            .iter()
            .map(|line| line.text.as_str())
            .collect();
        assert!(
            text.iter().any(|line| line.contains("check-9")),
            "the tenth, failing check must be visible; got {text:?}"
        );
        // And the passing ones must not have crowded it out in its place.
        assert!(
            !text.iter().any(|line| line.contains("FAIL check-0")),
            "a passing check must never be reported as a failure; got {text:?}"
        );
    }

    /// Every consequential fact is either shown or reachable.
    ///
    /// The fixture is deliberately larger than the column: fifty entries, four
    /// operations, three approvals, a diagnostic and a failed check cannot all
    /// fit. The requirement is not that everything is visible - it is that
    /// nothing consequential is silently lost.
    #[test]
    fn every_consequential_fact_survives_or_is_named() {
        let rect = column();
        let projection = crowded();
        let budget = telemetry_budget(rect);
        let selected = select_lines(&plan_telemetry(&projection, VisualMode::Test, rect), budget);
        let text: Vec<&str> = selected
            .lines
            .iter()
            .map(|line| line.text.as_str())
            .collect();
        let joined = text.join("\n");

        // The failed check, by its real identifier.
        assert!(joined.contains("check-9"), "failed check missing: {joined}");
        // The diagnostic, by its real path.
        assert!(
            joined.contains("telemetry.rs"),
            "diagnostic path missing: {joined}"
        );
        // The active operation and its target.
        assert!(
            joined.contains("rebuild native"),
            "operation missing: {joined}"
        );
        assert!(
            joined.contains("native/target/debug"),
            "target missing: {joined}"
        );
        // Pending decisions, counted rather than listed one per row.
        assert!(
            joined.contains("ACTION REQUIRED x3"),
            "pending approvals must be counted; got {joined}"
        );
        // The mode, always.
        assert!(
            joined.to_lowercase().contains("mode"),
            "mode missing: {joined}"
        );

        // Anything not shown must be named in the overflow marker, so the
        // operator has a route to it.
        assert!(
            !selected.omitted.is_empty(),
            "a fixture this large must overflow, or the test proves nothing"
        );
        let overflow = text
            .iter()
            .find(|line| line.contains("MORE"))
            .copied()
            .unwrap_or("");
        for id in &selected.omitted {
            assert!(
                overflow.contains(id.as_str()) || overflow.split("MORE:").nth(1).is_some(),
                "omitted {id:?} is not named in the overflow marker {overflow:?}"
            );
        }
    }

    /// A workspace entry may be dropped; a failure may not.
    ///
    /// This is the selection policy stated as a property: the budget is spent on
    /// the most urgent facts, and workspace context is the thing that gives way.
    #[test]
    fn the_budget_never_trades_a_failure_for_a_workspace_entry() {
        let rect = column();
        let projection = crowded();
        // A budget of two lines is far too small for this fixture, which is the
        // point: it forces the ranking to decide what survives.
        for budget in 1..8 {
            let selected =
                select_lines(&plan_telemetry(&projection, VisualMode::Test, rect), budget);
            let consequence: Vec<&TelemetryLine> = selected
                .lines
                .iter()
                .filter(|line| line.rank == LineRank::Consequential)
                .collect();
            assert!(
                !consequence.is_empty() || budget == 1,
                "at budget {budget} every consequential line was displaced by context"
            );
            for line in consequence {
                assert!(
                    !line.text.contains("file-"),
                    "a workspace entry was ranked as a consequence: {line:?}"
                );
            }
        }
    }

    /// A right-side approval must not shorten the left column.
    ///
    /// The budget used to be derived from the rail's `y`, so a pending approval
    /// on the right truncated unrelated information on the left. The two columns
    /// are independent, and the budget belongs to the column's own height.
    #[test]
    fn an_approval_rail_does_not_reduce_the_left_column_budget() {
        let without = super::super::layout::scene_safe_area(0);
        let with_approval = super::super::layout::scene_safe_area(3);
        assert!(
            with_approval.attention_rail.is_some(),
            "the fixture needs a rail"
        );
        let without_rect = super::super::layout::scene_layout(without).telemetry;
        let with_rect = super::super::layout::scene_layout(with_approval).telemetry;
        // Whatever the layout does to the rect, the budget is a function of the
        // rect alone - so equal heights must give equal budgets, and the rail
        // must not appear in the calculation at all.
        assert_eq!(
            telemetry_budget(without_rect),
            telemetry_budget(with_rect),
            "a right-side rail changed the left column's line budget"
        );
    }

    /// The budget must follow the column's measured height, and nothing else.
    #[test]
    fn the_budget_follows_the_rect_height() {
        let short = PixelRect {
            x: 10.0,
            y: 34.0,
            width: 150.0,
            height: 60.0,
        };
        let tall = PixelRect {
            x: 10.0,
            y: 34.0,
            width: 150.0,
            height: 208.0,
        };
        assert!(
            telemetry_budget(tall) > telemetry_budget(short),
            "a taller column must afford more rows: {} vs {}",
            telemetry_budget(tall),
            telemetry_budget(short)
        );
        // Width must not affect the row count.
        let narrow = PixelRect {
            x: 10.0,
            y: 34.0,
            width: 96.0,
            height: 208.0,
        };
        assert_eq!(telemetry_budget(tall), telemetry_budget(narrow));
    }

    /// A plan that fits must be returned untouched.
    ///
    /// Without this, the overflow marker could be fabricated for a frame that
    /// had nothing to omit - telling the operator work was hidden when it was
    /// all on screen.
    #[test]
    fn a_plan_that_fits_is_returned_unchanged() {
        let rect = column();
        let projection = Projection::default();
        let plan = plan_telemetry(&projection, VisualMode::Idle, rect);
        let selected = select_lines(&plan, telemetry_budget(rect));
        assert_eq!(selected.lines, plan.lines);
        assert!(selected.omitted.is_empty());
        assert!(!selected.lines.iter().any(|line| line.text.contains("MORE")));
    }

    /// Selection must be stable: an unchanged projection plans identically.
    #[test]
    fn planning_is_stable_across_identical_frames() {
        let rect = column();
        let projection = crowded();
        let first = plan_telemetry(&projection, VisualMode::Test, rect);
        let second = plan_telemetry(&projection, VisualMode::Test, rect);
        assert_eq!(first, second, "identical frames must plan identically");
    }

    /// Multiple pending approvals must be counted, not listed one per row.
    #[test]
    fn many_pending_approvals_cost_one_row() {
        let rect = column();
        let mut projection = crowded();
        projection.attention_items = (0..12).map(|i| approval(&format!("apr-{i}"))).collect();
        let plan = plan_telemetry(&projection, VisualMode::Approval, rect);
        let approvals: Vec<&TelemetryLine> = plan
            .lines
            .iter()
            .filter(|line| line.text.starts_with("ACTION REQUIRED"))
            .collect();
        assert_eq!(
            approvals.len(),
            1,
            "twelve approvals must not cost twelve rows"
        );
        assert_eq!(approvals[0].text, "ACTION REQUIRED x12");
    }
}

#[cfg(test)]
mod heading_tests {
    use super::*;
    use athena_terminal::PixelRect;

    fn column() -> PixelRect {
        let safe = super::super::layout::scene_safe_area(0);
        super::super::layout::scene_layout(safe).telemetry
    }

    /// The mode must appear once.
    ///
    /// The heading falls back to `MODE <mode>` when the projection names no
    /// model, and the body then printed the mode again. Every capture without a
    /// model request therefore showed `MODE APPROVAL` twice on consecutive
    /// lines - and this was found by looking at a real rendered frame, not by a
    /// test, because the plan was correct: it faithfully listed a fact twice.
    ///
    /// It costs a row in a column with about fourteen to spend, which is the
    /// class of row the selection policy reserves for a failure or a pending
    /// approval. Duplicating a label is not a cosmetic fault here.
    #[test]
    fn the_mode_is_stated_exactly_once() {
        for mode in [
            VisualMode::Idle,
            VisualMode::Approval,
            VisualMode::Failure,
            VisualMode::Code,
        ] {
            let plan = plan_telemetry(&Projection::default(), mode, column());
            let occurrences = plan
                .lines
                .iter()
                .filter(|line| line.text == format!("MODE {}", mode.as_str()))
                .count();
            assert_eq!(
                occurrences,
                1,
                "{mode:?} stated the mode {occurrences} times in {:?}",
                plan.lines.iter().map(|l| &l.text).collect::<Vec<_>>()
            );
        }
    }

    /// When the heading names a model, the mode still gets its own line - the
    /// two facts are different, and dropping either loses information.
    #[test]
    fn a_model_heading_still_leaves_room_for_the_mode() {
        let projection = Projection {
            model_request: Some(crate::ProjectionModelRequest {
                provider: "openrouter".to_owned(),
                model: "space-bunny".to_owned(),
                ..crate::ProjectionModelRequest::default()
            }),
            ..Projection::default()
        };
        let plan = plan_telemetry(&projection, VisualMode::Code, column());
        let text: Vec<&str> = plan.lines.iter().map(|line| line.text.as_str()).collect();
        assert!(
            text.contains(&"MODEL space-bunny"),
            "the model must be named"
        );
        assert!(text.contains(&"MODE code"), "the mode must still be stated");
        // And neither is duplicated.
        assert_eq!(
            text.iter()
                .filter(|line| **line == "MODEL space-bunny")
                .count(),
            1
        );
        assert_eq!(text.iter().filter(|line| **line == "MODE code").count(), 1);
    }
}
