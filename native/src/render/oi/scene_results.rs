//! The search and inspect result list.
//!
//! # Why this is separate from the scenes
//!
//! The other scenes each draw one subject. This one draws a *list*, and the
//! list has its own concerns - ranking, truncation, the marker that
//! distinguishes a file from a directory, and the highlight that travels when a
//! new search begins. Those grew the scenes module past its ratchet with code
//! no other scene calls.
//!
//! # What replaced what
//!
//! A sweep line travelling across a field of unlabelled circles. The
//! projection reported every node's id, label and kind and the drawer rendered
//! none of it, so the scene said "a search is happening" and nothing about what
//! it found. A list of handles is not something an operator can read, and a
//! circle with a handle beside it is exactly the "targets and stuff that
//! doesn't logically make sense" the design contract prohibits.

use super::compose::draw_dotted_line;
use super::layout::{SceneLayout, layout_tree};
use crate::render::primitives::draw_rect;
use crate::{Projection, VisualMode};

/// Draw Search and Inspect as a result list over the reported tree.
///
/// # What this replaced
///
/// A sweep line travelling across a field of circles, none of them labelled.
/// The projection reported every node's id, label and kind, and the drawer
/// rendered a circle per node with nothing in it - so the scene said "a search
/// is happening" and nothing about what it found.
///
/// The list is what a modern search surface shows: the query, the count, and
/// the results by name. The graph may still be drawn as secondary context when
/// the tree has real structure, but it is not the primary representation,
/// because an operator cannot act on a circle.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_workspace_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    phase: f32,
    mode: VisualMode,
    event_age: f32,
    plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    let tree = layout_tree(&projection.workspace_tree, layout.stage);
    // A typed search result is the only evidence of a match. The workspace
    // tree remains navigation context; it is never promoted to a result count.
    if let Some(search) = projection.search_results.as_ref() {
        draw_search_results(search, plan.primary, color, mode, render_target);
        return;
    }
    let active_id = projection
        .code_view
        .as_ref()
        .map(|code| code.path.as_str())
        .or_else(|| {
            projection
                .active_operation
                .as_ref()
                .and_then(|op| (!op.target.is_empty()).then_some(op.target.as_str()))
        });

    // The query, when the projection names one. Without typed results this is
    // labelled as context; it is not a count of matches.
    let query = projection.current_action.as_ref().and_then(|action| {
        // `query`, not `target`.
        //
        // `ProjectionAction` has both: `query` is what Athena is looking for
        // and `target` is where she is looking. The scene displayed `target`
        // under a search heading, so the operator saw the *scope* and never the
        // search expression - a search over `src/**` reading as though `src/**`
        // were the thing being found. The gate's fixture set
        // `"target": "handler_registry"`, which masked the defect entirely,
        // because the wrong field happened to contain the string the test
        // wanted to see.
        if !action.query.is_empty() {
            Some(action.query.clone())
        } else {
            None
        }
    });

    let panel = plan.primary;
    let right = panel.right() - 1.0;

    if tree.is_empty() {
        // Nothing to search. Say so rather than drawing an empty list, which
        // would imply zero results found rather than no search performed.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, panel.y + 4.0),
            if mode == VisualMode::Search {
                "no results reported"
            } else {
                "nothing reported to inspect"
            },
            (color.0 * 0.5, color.1 * 0.5, color.2 * 0.5),
            right,
            1.0,
            super::surfaces::TextRole::Status,
        );
        return;
    }

    // The header: the query, and how many results.
    // The header names what the tree *is*: workspace context. Without the
    // typed search-result projection below it, it is not evidence of a match.
    let mut row = panel.y + 2.0;
    super::text_raster::atlas_draw_and_record(
        render_target,
        (panel.x + 2.0, row),
        "WORKSPACE CONTEXT",
        (color.0 * 0.55, color.1 * 0.55, color.2 * 0.55),
        right,
        1.0,
        super::surfaces::TextRole::Status,
    );
    row += 9.0;
    if let Some(query) = query.as_deref() {
        let budget = super::surfaces::glyph_budget(right - (panel.x + 2.0));
        let shown = super::surfaces::fit_code_line(query, budget);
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
    let count = format!(
        "{} NODE{}",
        tree.len(),
        if tree.len() == 1 { "" } else { "S" }
    );
    super::text_raster::atlas_draw_and_record(
        render_target,
        (panel.x + 2.0, row),
        &count,
        (color.0 * 0.6, color.1 * 0.6, color.2 * 0.6),
        right,
        1.0,
        super::surfaces::TextRole::Status,
    );
    row += 10.0;
    draw_dotted_line(
        panel.x,
        row - 2.0,
        right,
        row - 2.0,
        (color.0 * 0.32, color.1 * 0.32, color.2 * 0.32),
    );

    // The results, by name.
    //
    // The node's own label, not its id: a file is *called* `router.rs` and
    // happens to have that id, while a generated object has an id and a
    // separate name. Drawing the id is drawing the handle, and a list of
    // handles is not something an operator can read.
    let row_height = 9.0_f32;
    let rows = ((panel.bottom() - row - 2.0) / row_height).floor().max(1.0) as usize;
    // The sweep's *position* survives, as a highlight that travels the list when
    // a new event begins - so "Athena began looking for X" is still visible, but
    // it moves over results the operator can read rather than over anonymous
    // nodes.
    // A rotating highlight is decoration, not provenance. Until the projection
    // carries a typed search-result id, the only true highlight is the node the
    // operator (or projection) has actually opened. The loop clock is therefore
    // no longer consumed here.
    let _ = (phase, event_age);
    for (index, node) in tree.iter().take(rows).enumerate() {
        let y = row + index as f32 * row_height;
        let is_active = active_id.is_some_and(|id| id == node.id);
        let tint = if is_active {
            (color.0 * 0.98, color.1 * 0.98, color.2 * 0.98)
        } else {
            (color.0 * 0.66, color.1 * 0.66, color.2 * 0.66)
        };
        // The kind, as a text prefix (audit item 19). The previous version
        // drew a 3x3 square node dot, which read as a game target rather than
        // as a status. A text prefix carries the same information in the
        // runner's own vocabulary.
        let marker = match node.kind.as_str() {
            "file" | "source" => "FILE",
            "directory" | "dir" | "folder" => "DIR",
            _ => "NODE",
        };
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, y),
            marker,
            (color.0 * 0.45, color.1 * 0.45, color.2 * 0.45),
            panel.x + 16.0,
            1.0,
            super::surfaces::TextRole::Status,
        );
        if is_active {
            draw_rect(panel.x, y + 1.0, 1.0, 7.0, tint);
        }
        let text_x = panel.x + 20.0;
        super::text_raster::atlas_draw_and_record(
            render_target,
            (text_x, y),
            marker,
            (color.0 * 0.45, color.1 * 0.45, color.2 * 0.45),
            text_x + 6.0,
            1.0,
            super::surfaces::TextRole::Status,
        );
        let budget = super::surfaces::glyph_budget(right - text_x);
        let shown = super::surfaces::fit_code_line(&node.label, budget);
        super::text_raster::atlas_draw_and_record(
            render_target,
            (text_x, y),
            &shown,
            tint,
            right,
            1.0,
            super::surfaces::TextRole::Subject,
        );
    }
}

/// Draw the typed search-result surface.
///
/// The projection owns search identity and truth. The renderer labels the
/// lifecycle, shows the query and scope separately, highlights only a result
/// reported active, and says explicitly when data is unavailable or partial.
/// A completed zero-match search is a real answer, not a return to workspace
/// context.
#[allow(clippy::too_many_arguments)]
fn draw_search_results(
    search: &crate::ProjectionSearchResults,
    panel: crate::x11::PixelRect,
    color: (f32, f32, f32),
    mode: VisualMode,
    render_target: &super::target::OiTarget,
) {
    let right = panel.right() - 1.0;
    let left = panel.x + 2.0;
    let heading = if mode == VisualMode::Search {
        "SEARCH RESULTS"
    } else {
        "INSPECTION RESULTS"
    };
    let mut row = panel.y + 2.0;
    super::text_raster::atlas_draw_and_record(
        render_target,
        (left, row),
        heading,
        (color.0 * 0.55, color.1 * 0.55, color.2 * 0.55),
        right,
        1.0,
        super::surfaces::TextRole::Status,
    );
    row += 9.0;
    for (label, value) in [("&Q", search.query.as_str()), ("IN", search.scope.as_str())] {
        if value.is_empty() {
            continue;
        }
        let prefix = format!("{label} {value}");
        super::text_raster::atlas_draw_and_record(
            render_target,
            (left, row),
            &prefix,
            (color.0 * 0.9, color.1 * 0.9, color.2 * 0.9),
            right,
            1.0,
            super::surfaces::TextRole::Subject,
        );
        row += 8.0;
    }
    let status = match search.status.to_ascii_lowercase().as_str() {
        "complete" | "completed" => "COMPLETE",
        "partial" => "PARTIAL",
        "searching" | "running" => "SEARCHING",
        _ => "NO RESULT DATA",
    };
    super::text_raster::atlas_draw_and_record(
        render_target,
        (left, row),
        status,
        (color.0 * 0.6, color.1 * 0.6, color.2 * 0.6),
        right,
        1.0,
        super::surfaces::TextRole::Status,
    );
    row += 10.0;
    draw_dotted_line(
        panel.x,
        row - 2.0,
        right,
        row - 2.0,
        (color.0 * 0.32, color.1 * 0.32, color.2 * 0.32),
    );
    let row_height = 9.0_f32;
    let visible = ((panel.bottom() - row - 2.0) / row_height).floor().max(0.0) as usize;
    if search.status.trim().is_empty() {
        super::text_raster::atlas_draw_and_record(
            render_target,
            (left, row + 2.0),
            "RESULT DATA UNAVAILABLE",
            (color.0 * 0.55, color.1 * 0.55, color.2 * 0.55),
            right,
            1.0,
            super::surfaces::TextRole::Status,
        );
        return;
    }
    if search.results.is_empty() {
        let message = if status == "COMPLETE" {
            "0 MATCHES"
        } else if status == "PARTIAL" {
            "NO MATCHES YET"
        } else {
            "NO MATCHES"
        };
        super::text_raster::atlas_draw_and_record(
            render_target,
            (left, row + 2.0),
            message,
            (color.0 * 0.8, color.1 * 0.8, color.2 * 0.8),
            right,
            1.0,
            super::surfaces::TextRole::Subject,
        );
        return;
    }
    for (index, result) in search.results.iter().take(visible).enumerate() {
        let y = row + index as f32 * row_height;
        let is_active = result.active;
        let tint = if is_active {
            (color.0 * 0.98, color.1 * 0.98, color.2 * 0.98)
        } else {
            (color.0 * 0.68, color.1 * 0.68, color.2 * 0.68)
        };
        // A FILE text prefix (audit item 19), not a square node dot.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 2.0, y),
            "FILE",
            (color.0 * 0.45, color.1 * 0.45, color.2 * 0.45),
            panel.x + 16.0,
            1.0,
            super::surfaces::TextRole::Status,
        );
        let text = if result.path.is_empty() {
            result.id.as_str()
        } else {
            result.path.as_str()
        };
        let shown = super::surfaces::fit_code_line(
            text,
            super::surfaces::glyph_budget(right - (panel.x + 20.0)),
        );
        super::text_raster::atlas_draw_and_record(
            render_target,
            (panel.x + 20.0, y),
            &shown,
            tint,
            right,
            1.0,
            super::surfaces::TextRole::Subject,
        );
    }
    if search.results.len() > visible {
        let more = format!("+{} MORE", search.results.len() - visible);
        let y = row + visible as f32 * row_height;
        super::text_raster::atlas_draw_and_record(
            render_target,
            (left, y),
            &more,
            (color.0 * 0.6, color.1 * 0.6, color.2 * 0.6),
            right,
            1.0,
            super::surfaces::TextRole::Status,
        );
    }
}
