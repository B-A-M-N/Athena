//! The topology drawers: a workspace tree and a runtime graph.
//!
//! # Why these are separate from the scenes
//!
//! A scene draws a *subject* - the file being edited, the checks being run, the
//! operation in flight. A topology draws a *structure* - how reported objects
//! relate to each other. They are different claims, and putting them in one
//! file made the scenes module grow past its ratchet with code no scene calls
//! directly.
//!
//! # The provenance rule
//!
//! Both of these draw nodes, and a node is operational geometry: it represents
//! something the projection reported. Every node therefore carries its own
//! identity. The design contract in `render/AGENTS.md` is that ambient
//! decoration may be unlabeled and operational geometry may not, and a circle
//! with no referent is exactly the "targets and stuff that doesn't logically
//! make sense" failure the rule exists to prevent.

use super::compose::draw_dotted_line;
use crate::ProjectionEntity;
use crate::render::primitives::draw_node;
use std::collections::HashMap;

pub(crate) use super::scenes::node_status_color;

/// Draw a runtime graph strictly inside `bounds`.
///
/// Edges and nodes are already laid out inside the planned rectangle; labels
/// are clipped to its right edge, so an extended label rectangle cannot reach
/// past the plan into the operation monitor. This is P1.3: the graph may exist
/// as secondary context, but its labels must respect the surface they are in.
pub(crate) fn draw_runtime_graph_confined(
    layout: &[(f32, f32, f32, &ProjectionEntity)],
    color: (f32, f32, f32),
    phase: f32,
    bounds: athena_terminal::PixelRect,
) {
    let dim = (color.0 * 0.45, color.1 * 0.45, color.2 * 0.45);
    let by_id: HashMap<&str, (f32, f32)> = layout
        .iter()
        .map(|(x, y, _, entity)| (entity.id.as_str(), (*x, *y)))
        .collect();
    for (x, y, _, entity) in layout {
        if let Some(parent_id) = entity.parent_id.as_deref() {
            if let Some((px, py)) = by_id.get(parent_id) {
                draw_dotted_line(*px, *py, *x, *y, dim);
            }
        }
    }
    for (x, y, radius, entity) in layout {
        let tint = node_status_color(&entity.status, color);
        draw_node(*x, *y, *radius, tint);
        let name = super::compose::entity_label(entity);
        if !name.is_empty() {
            let text_x = *x + *radius + 2.0;
            // The label's right edge is the *planned* rectangle's edge, not a
            // fixed 120px allowance that can reach into the primary surface.
            let right = bounds.right() - 1.0;
            let budget = super::surfaces::glyph_budget(right - text_x);
            if budget > 0 {
                super::text_raster::pixel_text_styled_as(
                    text_x,
                    *y - 3.0,
                    &super::surfaces::fit_code_line(&name, budget),
                    (tint.0 * 0.8, tint.1 * 0.8, tint.2 * 0.8),
                    right,
                    crate::render::chassis::BitmapTextStyle::Phosphor,
                    super::surfaces::TextRole::Subject,
                );
            }
        }
    }
    let _ = phase;
}
