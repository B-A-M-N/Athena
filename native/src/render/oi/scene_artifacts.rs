//! The OI's *live artifact* scenes: the surfaces that show real work.
//!
//! # Why these are separate from `scenes.rs`
//!
//! `scenes.rs` draws the scenes whose subject is a topology - a workspace tree,
//! a runtime graph, a plane - because those are pictures of a structure. This
//! module draws the scenes whose subject is *the work itself*: the file being
//! edited, the checks being run. The two have different obligations, and
//! mixing them is what produced the defect.
//!
//! `draw_code_scene` received a `ProjectionCodeView` carrying `path`,
//! `language`, `text`, `lines`, `diff`, `mutation_state` and
//! `preview_truncated` and rendered none of it. It drew a tree and a caret.
//! `scenes_semantic.rs` described Code's focal object as `"code-diff"` and the
//! test passed, because it compared a hand-written string to itself. The
//! golden was certifying an intention, and nobody had connected it to the
//! drawing.
//!
//! # The contract these scenes carry
//!
//! A scene in this module must be able to answer: what real thing in the
//! current execution does this show, and where is that thing named? If the
//! projection reports no artifact, the scene *says so* rather than drawing an
//! empty frame that implies one exists. `scripts/check-native-oi-semantics`
//! asserts it against captured frames, using the strings the renderer records
//! having rasterised.

use super::compose::draw_dotted_line;
use super::layout::{SceneLayout, layout_tree};
use crate::Projection;
use crate::render::primitives::{draw_rect, with_scissor};
use crate::render::theme::{FAILURE, SUCCESS};
use athena_terminal::PixelRect;

/// Draw Code mode as a live source and diff view.
///
/// # What this replaced
///
/// `draw_code_scene` received a `ProjectionCodeView` carrying `path`,
/// `language`, `text`, `lines`, `diff`, `mutation_state` and
/// `preview_truncated`, and rendered none of it. It drew a workspace tree and
/// a caret beside a node. Meanwhile `scenes_semantic.rs` described Code's
/// focal object as `"code-diff"` and the test passed - because the test
/// described an *intended* semantic rather than anything an operator could
/// see. That is the failure this function exists to correct: the focal object
/// is now the file.
///
/// The workspace tree is not deleted; it is demoted. It was the main event
/// because there was nothing else, and it stays as a thin left gutter showing
/// which file is open among its siblings. The stage belongs to the code.
///
/// # The 384x256 budget
///
/// The scene is a fixed low-resolution framebuffer with a 6px-wide pixel font,
/// so the window is a *window*: it shows the region around the mutation, with
/// real line numbers, real change markers, and the real text. The viewport
/// follows the projection's `mutation_state` and the diff rather than sitting
/// at a fixed position, so when Athena is editing line 200 the operator sees
/// line 200.
pub(crate) fn draw_code_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    let empty = crate::ProjectionCodeView::default();
    let view = projection.code_view.as_ref().unwrap_or(&empty);
    let surface = super::surfaces::source_surface(view);

    if surface.is_empty() {
        // No file is reported. Drawing an empty code frame would imply one
        // exists, so the scene states the absence and falls back to the
        // workspace context, which is at least real.
        draw_code_absence(projection, layout, color, plan, render_target);
        return;
    }

    // The stage, inset for the file's own frame. The stage is the focal
    // region; nothing is drawn over it that is not either the file or its
    // identity.
    // The chrome's secondary context line occupies the first band of the body
    // across the full width, so the panel's own header starts below it. Sharing
    // the row put the file's identity and the operation's context on top of
    // each other, and neither was readable.
    // The *planned* rectangle, not one derived here.
    //
    // The panel used to be built from `layout.stage` inside the draw function,
    // so composition - which reserves what the character must not cover - had
    // no way to know it existed. The two are now the same value by
    // construction: `surface_plan` runs before composition, composition
    // reserves from it, and this draws into it.
    let panel = plan.primary;
    let header_height = 9.0;
    let body_top = panel.y + header_height;
    let body = PixelRect {
        x: panel.x,
        y: body_top,
        width: panel.width,
        height: (panel.bottom() - body_top).max(8.0),
    };

    // Identity first. The telemetry column already names the file, so the
    // panel's header does not repeat it - it says what the panel is *showing*
    // (the live source, and how much of it), which the telemetry does not.
    //
    // The file itself used to be built here and *published* without being
    // drawn, on the reasoning that the gate is about what the operator can see
    // "overall" and the telemetry's mention counts. It does not: the gate
    // asserts against what the glyph path rasterised, and a span with no draw
    // behind it is precisely the lie the span model exists to remove. The
    // caption is therefore not computed here at all.
    // Edits, not rows: a one-line change renders as two rows, and an operator
    // reading "+2 CHANGED" for a single edit would be misled about how much
    // Athena touched.
    let view_kind = if surface.unpositioned {
        "SOURCE · UNPOSITIONED DIFF".to_owned()
    } else if surface.edit_count() == 0 {
        "SOURCE".to_owned()
    } else {
        format!("SOURCE +{} CHANGED", surface.edit_count())
    };
    let header = (color.0 * 0.92, color.1 * 0.92, color.2 * 0.92);
    super::text_raster::atlas_draw_and_record(
        render_target,
        (panel.x + 1.0, panel.y),
        &view_kind,
        header,
        panel.right(),
        1.0,
        super::surfaces::TextRole::Status,
    );
    // The mutation state, right-aligned, so the operator can tell what Athena
    // is doing to the file without reading the telemetry column for it.
    if !surface.mutation.is_empty() {
        let state = super::surfaces::tail(&surface.mutation, 12);
        let state_width = state.chars().count() as f32 * 6.0;
        super::text_raster::atlas_draw_and_record(
            render_target,
            ((panel.right() - state_width - 1.0).max(panel.x), panel.y),
            &state,
            (color.0 * 0.6, color.1 * 0.6, color.2 * 0.6),
            panel.right(),
            1.0,
            super::surfaces::TextRole::Content,
        );
    }
    draw_dotted_line(
        panel.x,
        panel.y + header_height - 1.0,
        panel.right(),
        panel.y + header_height - 1.0,
        (color.0 * 0.38, color.1 * 0.38, color.2 * 0.38),
    );

    // The window: the lines around the mutation, at the font's own pitch.
    let line_height = 8.0 / crate::render::primitives::current_density_scale();
    // Enough for a three-digit line number, a gap, and the change marker. A
    // four-digit number is truncated rather than allowed to overrun into the
    // text, which is what made the source unreadable.
    const GUTTER: f32 = 26.0;
    const MARKER: f32 = 5.0;
    let rows = ((body.height / line_height).floor() as usize).max(1);
    // The viewport follows the caret: the mutation is what the operator is
    // watching, and a window that does not follow it shows the wrong lines.
    let window = window_around(&surface, rows);

    // Independent clipping for the primary artifact. A fitted line is still a
    // glyph draw, and a fitted glyph can overrun by a pixel at the edge; the
    // scissor is the last authority, not the fit calculation.
    with_scissor(crate::render::oi::RENDER_HEIGHT as i32, body, || {
        for (offset, line) in window.iter().enumerate() {
            let y = body.y + offset as f32 * line_height;
            // Removed lines are what is *not* in the file; they are shown, and in
            // the failure tint, because a diff that hides a deletion is not a diff.
            let tint = match line.change {
                super::surfaces::LineChange::Context => {
                    (color.0 * 0.78, color.1 * 0.78, color.2 * 0.78)
                }
                super::surfaces::LineChange::Added => {
                    crate::render::theme::rgb(crate::render::theme::SUCCESS)
                }
                super::surfaces::LineChange::Removed => {
                    crate::render::theme::rgb(crate::render::theme::FAILURE)
                }
            };
            // The gutter: line number, then the change marker. A removed line has
            // no number because it has no position in the file, and inventing one
            // would be a lie about where the line is.
            let number = if line.number > 0 {
                let text = line.number.to_string();
                if text.chars().count() > 3 {
                    // Keep the low digits: 1234 shows as 234, which still orders
                    // correctly against its neighbours and cannot overrun.
                    text.chars().skip(text.chars().count() - 3).collect()
                } else {
                    text
                }
            } else {
                "-".to_owned()
            };
            let dim = (color.0 * 0.45, color.1 * 0.45, color.2 * 0.45);
            super::text_raster::atlas_draw_and_record(
                render_target,
                (body.x + 1.0, y),
                &number,
                dim,
                body.x + GUTTER,
                1.0,
                super::surfaces::TextRole::Status,
            );
            // The change marker, in the surface's own vocabulary, so what the test
            // asserts on and what the screen shows are the same string.
            super::text_raster::atlas_draw_and_record(
                render_target,
                (body.x + GUTTER, y),
                line.change.marker(),
                tint,
                body.x + GUTTER + MARKER,
                1.0,
                super::surfaces::TextRole::Status,
            );
            // Fitted to the width the text column actually has, and fitted as
            // *code*: a source line is identified by its beginning, so this keeps
            // the indentation, the declaration and the start of the expression and
            // marks the truncation at the right. `tail` - right for a path - kept
            // the end and produced `...ndants.iter().find(|c| c.is_valid())`, which
            // is not a line anyone can read.
            let text_width = body.right() - (body.x + GUTTER + MARKER) - 1.0;
            let fitted = super::surfaces::fit_code_line(
                line.text.trim_end(),
                super::surfaces::glyph_budget(text_width),
            );
            super::text_raster::atlas_draw_and_record(
                render_target,
                (body.x + GUTTER + MARKER, y),
                &fitted,
                tint,
                body.right() - 1.0,
                1.0,
                super::surfaces::TextRole::Content,
            );
        }
    });

    // The caret: a real cursor beside the line being changed, in the surface's
    // own phosphor. It is drawn on the line the projection's own diff names,
    // not at a position chosen by eye.
    if let Some(caret) = surface.caret {
        if let Some(row) = window.iter().position(|line| line.number == caret) {
            let y = body.y + row as f32 * line_height;
            // A bounded blink on the continuous clock: a caret that never
            // blinks is a rule, and one that blinks on a mode-dependent phase
            // jumps when the mode changes.
            let lit = 0.55 + 0.45 * (phase * std::f32::consts::TAU * 0.8).sin();
            draw_rect(
                body.x + GUTTER + MARKER - 2.0,
                y + 1.0,
                1.0,
                line_height - 2.0,
                (color.0 * lit, color.1 * lit, color.2 * lit),
            );
        }
    }

    // Truncation is stated. A window that is a slice of a longer file looks
    // identical to a whole file unless something says otherwise, and the
    // operator reading a partial view needs to know it is partial.
    if surface.truncated {
        let more = "...";
        super::text_raster::atlas_draw_and_record(
            render_target,
            ((body.right() - 18.0).max(body.x), body.bottom() - 7.0),
            more,
            (color.0 * 0.5, color.1 * 0.5, color.2 * 0.5),
            body.right(),
            1.0,
            super::surfaces::TextRole::Content,
        );
    }

    // The workspace tree is demoted to a thin gutter: which file is open among
    // its siblings. It was the main event because there was nothing else.
    // The file list draws strictly inside the plan's secondary rectangle. It
    // no longer invents a strip from the raw stage, so it cannot overlap the
    // lower part of the source view.
    draw_workspace_gutter(
        projection,
        plan.secondary,
        color,
        view.path.as_str(),
        render_target,
    );
}

/// A window of rows centred on the caret, clamped to the file.
fn window_around(
    surface: &super::surfaces::SourceSurface,
    rows: usize,
) -> Vec<&super::surfaces::SourceLine> {
    if surface.lines.len() <= rows {
        return surface.lines.iter().collect();
    }
    let caret = surface.caret.unwrap_or(0) as usize;
    let index = surface
        .lines
        .iter()
        .position(|line| line.number as usize == caret.max(1))
        .unwrap_or(0);
    // Centre the caret, biased to keep the first visible line meaningful.
    let start = index
        .saturating_sub(rows / 2)
        .min(surface.lines.len() - rows);
    surface.lines[start..start + rows].iter().collect()
}

/// Draw Read as the same bounded document viewer Code uses.
///
/// There is no separate node-relative renderer. A matching workspace node may
/// focus the reading context, but the document is drawn from the projection's
/// own `code_view`, inside the planned primary rectangle, and bounded by the
/// visible row budget. A large file cannot push its origin off screen, and the
/// presence or absence of a tree node cannot change its fidelity.
pub(crate) fn draw_read_scene(
    projection: &Projection,
    _layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    let empty = crate::ProjectionCodeView::default();
    let view = projection.code_view.as_ref().unwrap_or(&empty);
    let surface = super::surfaces::source_surface(view);
    let panel = plan.primary;

    if surface.is_empty() {
        // Nothing readable was projected. Say so rather than drawing a
        // decorative ring that implies a document exists.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, panel.y + 4.0),
            if plan.has_primary {
                "READING"
            } else {
                "NO READABLE ARTIFACT"
            },
            (color.0 * 0.65, color.1 * 0.65, color.2 * 0.65),
            panel.right(),
            1.0,
            super::surfaces::TextRole::Status,
        );
        return;
    }

    let line_height = 8.0 / crate::render::primitives::current_density_scale();
    let rows = ((panel.height / line_height).floor() as usize).max(1);
    let caret = surface.caret.unwrap_or(1) as usize;
    let index = surface
        .lines
        .iter()
        .position(|line| line.number as usize == caret.max(1))
        .unwrap_or(0);
    let start = if surface.lines.len() <= rows {
        0
    } else {
        index
            .saturating_sub(rows / 2)
            .min(surface.lines.len() - rows)
    };
    for (offset, line) in surface.lines[start..start + rows.min(surface.lines.len())]
        .iter()
        .enumerate()
    {
        let y = panel.y + 2.0 + offset as f32 * line_height;
        let budget = super::surfaces::glyph_budget(panel.right() - (panel.x + 4.0));
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, y),
            &super::surfaces::fit_code_line(line.text.trim_end(), budget),
            (color.0 * 0.74, color.1 * 0.74, color.2 * 0.74),
            panel.right(),
            1.0,
            super::surfaces::TextRole::Content,
        );
    }
    if surface.truncated {
        let shown = start + rows.min(surface.lines.len());
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, panel.bottom() - 8.0),
            &format!("ROWS {}–{} OF {}", start + 1, shown, surface.lines.len()),
            (color.0 * 0.5, color.1 * 0.5, color.2 * 0.5),
            panel.right(),
            1.0,
            super::surfaces::TextRole::Status,
        );
    }
    let _ = phase;
}

/// The file's siblings, as a thin left gutter.
///
/// Context, not the focal object: which file is open among the ones the
/// projection reported.
fn draw_workspace_gutter(
    projection: &Projection,
    strip: PixelRect,
    color: (f32, f32, f32),
    active: &str,
    render_target: &super::target::OiTarget,
) {
    if strip.width <= 0.0 || strip.height <= 0.0 {
        return;
    }
    // Siblings only, so the strip does not claim to be the whole workspace.
    // The tree is used for identity, and the drawing is bounded by the planned
    // strip rather than by the flattened forest.
    let tree = layout_tree(
        &projection.workspace_tree,
        athena_terminal::PixelRect {
            x: strip.x,
            y: strip.y,
            width: strip.width,
            height: strip.height.max(0.0),
        },
    );
    if tree.len() < 2 {
        return;
    }
    let y = strip.y;
    let dim = (color.0 * 0.5, color.1 * 0.5, color.2 * 0.5);
    super::text_raster::atlas_draw_and_record(
        render_target,
        (strip.x, y),
        "FILES",
        (color.0 * 0.34, color.1 * 0.34, color.2 * 0.34),
        strip.right(),
        1.0,
        super::surfaces::TextRole::Content,
    );
    let mut row = y + 9.0;
    // The active file's *siblings*, and only then.
    //
    // This flattened the whole workspace and rendered the first eight nodes,
    // so a gutter headed "FILES" could show a root directory, two unrelated
    // folders and a file from another tree while the file being edited sat
    // nowhere in it. The name in the comment did not match the behaviour.
    //
    // Siblings are what the operator is navigating between: the other files
    // beside the one that is open. Ancestry is context worth one line, so the
    // path to the active file is shown above the list rather than the list being
    // replaced by it.
    let active_index = tree.iter().position(|node| node.id == active);
    let siblings: Vec<usize> = match active_index.and_then(|index| tree[index].parent) {
        Some(parent) => tree[parent].children.clone(),
        // No parent: the active node is a root, so its siblings are the roots.
        None => {
            let roots: Vec<usize> = (0..tree.len())
                .filter(|index| tree[*index].parent.is_none())
                .collect();
            if active_index.is_some() {
                roots
            } else {
                // No active file: the roots are the only sensible listing.
                roots
            }
        }
    };
    // The path to the active file, when there is one, so the strip says *where*
    // in the workspace this list sits.
    if let Some(index) = active_index {
        let mut path = vec![tree[index].label.clone()];
        let mut cursor = tree[index].parent;
        while let Some(parent) = cursor {
            path.push(tree[parent].label.clone());
            cursor = tree[parent].parent;
        }
        path.reverse();
        let joined = path.join("/");
        super::text_raster::atlas_draw_and_record(
            render_target,
            (strip.x + 2.0, row),
            &super::surfaces::fit_code_line(
                &joined,
                super::surfaces::glyph_budget(strip.width - 2.0),
            ),
            (color.0 * 0.42, color.1 * 0.42, color.2 * 0.42),
            strip.right(),
            1.0,
            super::surfaces::TextRole::Subject,
        );
        row += 9.0;
    }
    for index in siblings {
        if row > strip.bottom() - 7.0 {
            break;
        }
        let node = &tree[index];
        let is_active = !active.is_empty() && node.id == active;
        let tint = if is_active {
            (color.0 * 0.95, color.1 * 0.95, color.2 * 0.95)
        } else {
            dim
        };
        if is_active {
            draw_rect(strip.x - 1.0, row, 1.0, 7.0, tint);
        }
        // The node's own label, not its id: a file is *called* something, and a
        // list of handles is not something an operator can read.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (strip.x + 2.0, row),
            &super::surfaces::fit_code_line(
                &node.label,
                super::surfaces::glyph_budget(strip.width - 2.0),
            ),
            tint,
            strip.right(),
            1.0,
            super::surfaces::TextRole::Subject,
        );
        row += 8.0;
    }
}

/// Code with no file reported.
///
/// The scene states the absence rather than drawing an empty code frame,
/// which would imply a file exists, and falls back to the workspace context -
/// which is at least real content.
fn draw_code_absence(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    let cx = layout.stage.x + layout.stage.width * 0.5;
    let cy = layout.stage.y + layout.stage.height * 0.42;
    let dim = (color.0 * 0.55, color.1 * 0.55, color.2 * 0.55);
    super::text_raster::atlas_draw_and_record(
        render_target,
        (cx - 40.0, cy),
        "NO FILE OPEN",
        dim,
        layout.stage.right(),
        1.0,
        super::surfaces::TextRole::Status,
    );
    // Whatever the projection did report is still worth showing, so the scene
    // is not simply blank.
    if let Some(operation) = projection.active_operation.as_ref() {
        let detail = if operation.target.is_empty() {
            operation.label.clone()
        } else {
            operation.target.clone()
        };
        super::text_raster::atlas_draw_and_record(
            render_target,
            (cx - 40.0, cy + 9.0),
            &super::surfaces::tail(&detail, 40),
            (color.0 * 0.4, color.1 * 0.4, color.2 * 0.4),
            layout.stage.right(),
            1.0,
            super::surfaces::TextRole::Content,
        );
    }
    draw_workspace_gutter(projection, plan.secondary, color, "", render_target);
}

/// Draw an executing operation as a task monitor.
///
/// # What this replaced
///
/// `draw_execute_scene` drew a runtime graph: circles for reported entities,
/// packets on the edges between them, a halo on the active one. The projection
/// already carries what is actually running - the command, the target, the
/// state, the progress, the streamed output - and none of it was on screen.
///
/// A topology of a process graph does not say what Athena is doing. A command,
/// its target, how far along it is and what it has printed does. The graph
/// remains as secondary context, because the relationships are real when the
/// projection reports them; it is no longer the primary representation, because
/// it is not the most useful one.
///
/// The panel is the *planned* rectangle, so the character is placed against
/// exactly what is drawn here.
pub(crate) fn draw_operation_scene(
    projection: &Projection,
    _layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    let surface = super::surfaces::operation_surface(projection);
    let panel = plan.primary;

    if surface.is_empty {
        // Nothing is reported. Say so rather than drawing a graph of nothing,
        // which is what this scene used to do in every Execute frame that did
        // not happen to carry runtime entities.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, panel.y + 4.0),
            "no operation reported",
            (color.0 * 0.45, color.1 * 0.45, color.2 * 0.45),
            panel.right(),
            1.0,
            super::surfaces::TextRole::Status,
        );
        return;
    }

    let mut row = panel.y + 2.0;
    let right = panel.right() - 1.0;

    // The state, on its own line: what kind of moment this is.
    let state = surface.state_word().to_ascii_uppercase();
    super::text_raster::atlas_draw_and_record(
        render_target,
        (panel.x + 2.0, row),
        &state,
        match state.as_str() {
            "FAILED" | "ERROR" => crate::render::theme::rgb(FAILURE),
            "COMPLETE" | "COMPLETED" | "DONE" => crate::render::theme::rgb(SUCCESS),
            _ => (color.0 * 0.85, color.1 * 0.85, color.2 * 0.85),
        },
        right,
        1.0,
        super::surfaces::TextRole::Status,
    );
    row += 9.0;

    // The command, or the target, or the label: whichever most names it.
    let subject = surface.subject();
    if !subject.is_empty() {
        let budget = super::surfaces::glyph_budget(right - (panel.x + 2.0));
        let shown = super::surfaces::fit_code_line(&subject, budget);
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, row),
            &shown,
            (color.0 * 0.95, color.1 * 0.95, color.2 * 0.95),
            right,
            1.0,
            super::surfaces::TextRole::Subject,
        );
        row += 9.0;
    }

    // The target, when the command did not already say it.
    if !surface.target.is_empty() && surface.target != subject {
        let budget = super::surfaces::glyph_budget(right - (panel.x + 2.0));
        let shown = super::surfaces::fit_code_line(&surface.target, budget);
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, row),
            &shown,
            (color.0 * 0.62, color.1 * 0.62, color.2 * 0.62),
            right,
            1.0,
            super::surfaces::TextRole::Subject,
        );
        row += 10.0;
    }

    // Determinate progress, as a bar with its own percentage. A bar without a
    // number is a decoration; the number is the information.
    if let Some(percent) = surface.progress {
        let label = format!("{percent:>3}%");
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, row),
            &label,
            (color.0 * 0.8, color.1 * 0.8, color.2 * 0.8),
            right,
            1.0,
            super::surfaces::TextRole::Status,
        );
        let bar_left = panel.x + 30.0;
        let bar_width = (right - bar_left - 2.0).max(8.0);
        let filled = (bar_width * f32::from(percent) / 100.0).round();
        draw_rect(
            bar_left,
            row + 1.0,
            bar_width,
            5.0,
            (color.0 * 0.16, color.1 * 0.16, color.2 * 0.16),
        );
        // A bounded shimmer on the head of the bar, so a running operation
        // reads as running. The bound matters: a bar that pulses in
        // proportion to its own progress is a second, redundant read.
        let shimmer = 0.75 + 0.25 * (phase * std::f32::consts::TAU * 0.8).sin();
        draw_rect(
            bar_left,
            row + 1.0,
            filled.max(1.0),
            5.0,
            (color.0 * shimmer, color.1 * shimmer, color.2 * shimmer),
        );
        row += 10.0;
    }

    // Visible row budget first, then select the newest lines that fit. Taking
    // the first five and cutting by height could leave the newest evidence
    // unseen when the panel is short.
    let budget_rows = (((panel.bottom() - row - 8.0).max(0.0)) / 8.0).floor() as usize;
    let skip = surface.output.len().saturating_sub(budget_rows);
    for line in surface.output.iter().skip(skip) {
        if row > panel.bottom() - 8.0 {
            break;
        }
        let budget = super::surfaces::glyph_budget(right - (panel.x + 2.0));
        let shown = super::surfaces::fit_code_line(line.trim_end(), budget);
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, row),
            &shown,
            (color.0 * 0.7, color.1 * 0.7, color.2 * 0.7),
            right,
            1.0,
            super::surfaces::TextRole::Content,
        );
        row += 8.0;
    }
}

/// Draw the verification view as a named check list.
///
/// # What this replaced
///
/// Five circles around a hub, in arbitrary check order, with the `phase`
/// argument accepted and ignored. The projection knows the checks are called
/// `parser_roundtrip`, `routing_fallback` and `cache_restore`; the screen
/// showed five interchangeable dots. An operator reading a test result had to
/// guess which circle was which, which makes the display decorative rather
/// than diagnostic.
///
/// Now the list is the list: the projection's own identifiers, with the status
/// marker a runner shows (`OK`, `XX`, `..`), and the checks still in flight
/// animated. Testing projects activity *outward* from the checks that are
/// running; verification consolidates reported results *inward*. The two are
/// the same truth travelling in opposite directions, which is what makes them
/// read differently without inventing a difference.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_test_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    entrance: f32,
    plan: &super::choreography::SceneBeat,
    surface_plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    draw_verification_list(
        projection,
        layout,
        color,
        phase,
        entrance,
        plan,
        false,
        surface_plan,
        render_target,
    )
}

/// Draw verification: the same list, consolidating the reported evidence.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_verify_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    entrance: f32,
    plan: &super::choreography::SceneBeat,
    surface_plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    draw_verification_list(
        projection,
        layout,
        color,
        phase,
        entrance,
        plan,
        true,
        surface_plan,
        render_target,
    )
}

pub(crate) fn check_row_height() -> f32 {
    9.0 / crate::render::primitives::current_density_scale()
}

#[allow(clippy::too_many_arguments)]
fn draw_verification_list(
    projection: &Projection,
    _layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    entrance: f32,
    beat_plan: &super::choreography::SceneBeat,
    _consolidating: bool,
    surface_plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    let surface = super::surfaces::verification_surface(projection);
    // The planned rectangle, for the same reason the Code panel is: composition
    // reserves what the character must not cover, and the scene draws into the
    // same value.
    let panel = surface_plan.primary;

    // The overall status, as reported, plus terminal counts. Pending and
    // skipped checks are not "done", and a queue of ten with one pass must not
    // read as ten percent complete evidence.
    let passed = surface
        .checks
        .iter()
        .filter(|check| check.status == "passed")
        .count();
    let failed = surface
        .checks
        .iter()
        .filter(|check| check.status == "failed")
        .count();
    let header = if surface.checks.is_empty() {
        "no checks reported".to_owned()
    } else if surface.status.is_empty() {
        format!("{}/{} OK  {} XX", passed, failed + passed, failed)
    } else {
        format!(
            "{}  {} OK  {} XX",
            surface.status.to_ascii_uppercase(),
            passed,
            failed
        )
    };
    super::text_raster::atlas_draw_and_record(
        render_target,
        (panel.x + 1.0, panel.y),
        &header,
        (color.0 * 0.9, color.1 * 0.9, color.2 * 0.9),
        panel.right(),
        1.0,
        super::surfaces::TextRole::Content,
    );
    draw_dotted_line(
        panel.x,
        panel.y + 8.0,
        panel.right(),
        panel.y + 8.0,
        (color.0 * 0.34, color.1 * 0.34, color.2 * 0.34),
    );

    if surface.checks.is_empty() {
        // Nothing is reported. Say so rather than drawing a ring of circles
        // that implies five checks exist.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 6.0, panel.y + 14.0),
            "the projection reported no checks",
            (color.0 * 0.4, color.1 * 0.4, color.2 * 0.4),
            panel.right(),
            1.0,
            super::surfaces::TextRole::Content,
        );
        return;
    }

    let rows = (((panel.height - 12.0) / check_row_height()).floor() as usize).max(1);
    let running = surface.running();
    // Which check the travelling mark belongs to: a running check, chosen from
    // the projection's own order rather than by index arithmetic over a
    // rotating decoration.
    let active = running.first().map(|check| check.id.as_str());

    // Priority: failures first, then running checks, then the rest, while
    // preserving report order inside each class. A failure below the fold is
    // exactly the one the operator needs to see.
    let ordered: Vec<&super::surfaces::CheckEntry> = surface
        .checks
        .iter()
        .filter(|check| check.status == "failed")
        .chain(surface.checks.iter().filter(|check| check.running))
        .chain(
            surface
                .checks
                .iter()
                .filter(|check| check.status != "failed" && !check.running),
        )
        .take(rows)
        .collect();
    let hidden = surface.checks.len().saturating_sub(rows);
    for (index, check) in ordered.into_iter().enumerate() {
        let y = panel.y + 12.0 + index as f32 * check_row_height();
        let settled = !check.running;
        let tint = if check.status == "failed" {
            crate::render::theme::rgb(FAILURE)
        } else if check.status == "passed" || check.status == "complete" {
            crate::render::theme::rgb(SUCCESS)
        } else if check.running {
            (color.0 * 0.95, color.1 * 0.95, color.2 * 0.95)
        } else {
            (color.0 * 0.45, color.1 * 0.45, color.2 * 0.45)
        };

        // The status marker, in the runner's own vocabulary.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 1.0, y),
            check.marker(),
            tint,
            panel.x + 16.0,
            1.0,
            super::surfaces::TextRole::Status,
        );
        // The check's own name. This is the whole point of the view: an
        // operator reading a failure must be able to see which check failed.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 18.0, y),
            &super::surfaces::tail(&check.id, 40),
            tint,
            panel.right() - 1.0,
            1.0,
            super::surfaces::TextRole::Subject,
        );

        // A running check carries the motion as an animated underline beneath
        // the row (audit item 18). The previous version fired a 2x4 projectile
        // across the row, which read as a game target rather than as activity.
        // A bounded underline pulse on the actual row communicates the same
        // state without implying that something is travelling anywhere.
        if check.running && active == Some(check.id.as_str()) {
            let strength = 0.55 + 0.25 * (phase * std::f32::consts::TAU * 0.8).sin();
            let span = (panel.width - 20.0).max(8.0);
            draw_rect(
                panel.x + 18.0,
                y + 6.0,
                span,
                1.0,
                (tint.0 * strength, tint.1 * strength, tint.2 * strength),
            );
        } else if !settled {
            let _ = entrance;
        }
    }

    if hidden > 0 {
        let y = panel.bottom() - 8.0;
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 1.0, y),
            &format!("+{} MORE", hidden),
            (color.0 * 0.5, color.1 * 0.5, color.2 * 0.5),
            panel.right(),
            1.0,
            super::surfaces::TextRole::Status,
        );
    }
    // The choreography's own list of running checks, when it disagrees with
    // the projection's, is the projection's truth that counts. This assertion
    // is here so a future change cannot quietly diverge the two.
    debug_assert!(
        beat_plan.running_checks.is_empty()
            || running
                .iter()
                .all(|check| beat_plan.running_checks.contains(&check.id)),
        "the choreography's running checks disagree with the projection's"
    );
}
