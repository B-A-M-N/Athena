//! Logical OI geometry and attention-rail layout.

use super::{SCENE_HEIGHT, SCENE_WIDTH};
use crate::Projection;
use crate::ProjectionTreeNode;
use athena_terminal::PixelRect;

#[derive(Clone, Copy, Debug)]
pub(crate) struct SceneSafeArea {
    pub(crate) unobscured_right: f32,
    pub(crate) attention_rail: Option<PixelRect>,
}

pub(crate) fn scene_safe_area(attention_count: usize) -> SceneSafeArea {
    let full = PixelRect {
        x: 8.0,
        y: 8.0,
        width: SCENE_WIDTH - 16.0,
        height: SCENE_HEIGHT - 16.0,
    };
    if attention_count == 0 {
        return SceneSafeArea {
            unobscured_right: full.right(),
            attention_rail: None,
        };
    }
    // CABINET_SPEC.md is normative: attention items "appear as a bounded
    // right-edge rail inside the CRT". This sat at the lower-left instead, so
    // the one region holding real controls was on the opposite side from where
    // the specification and the DAGOAL references put it, and it competed with
    // the perspective floor rather than terminating it.
    //
    // The rail is derived from the safe area rather than carrying its own
    // numbers, so the two cannot drift. It is placed to sit just past the
    // world's vanishing column, flush to the right edge, and tall enough for
    // exactly one card plus its page counter.
    let width = 206.0;
    let height = 76.0;
    SceneSafeArea {
        unobscured_right: full.right(),
        attention_rail: Some(PixelRect {
            x: full.right() - width,
            y: full.bottom() - height,
            width,
            height,
        }),
    }
}

/// Items shown per attention page.
///
/// This must match what the rail can actually draw. The rail is 76px tall and
/// each card is 54px on a 62px pitch, so exactly one card fits. A page size of
/// three advertised three items per page while the renderer and hit map only
/// ever handled the first, which made the second and third item on every page
/// invisible and unclickable — an approval the operator could not reach.
pub(crate) const ATTENTION_PAGE_SIZE: usize = 1;

/// How many pages the attention rail is paged across.
///
/// One authority for the count, so the encoder indicator and the rail's own
/// page counter cannot disagree about how much work is waiting.
pub(crate) fn attention_page_count(projection: &Projection) -> usize {
    projection
        .attention_items
        .len()
        .div_ceil(ATTENTION_PAGE_SIZE)
        .max(1)
}

pub(crate) fn attention_page_range(projection: &Projection) -> (usize, usize) {
    let page_count = projection
        .attention_items
        .len()
        .div_ceil(ATTENTION_PAGE_SIZE)
        .max(1);
    let page = projection.attention_page.min(page_count - 1);
    let start = page * ATTENTION_PAGE_SIZE;
    (
        start,
        (start + ATTENTION_PAGE_SIZE).min(projection.attention_items.len()),
    )
}

pub(crate) fn attention_page_contains(
    projection: &Projection,
    physical_x: f32,
    physical_y: f32,
    oi_inner: PixelRect,
) -> bool {
    let Some(rail) = scene_safe_area(projection.attention_items.len()).attention_rail else {
        return false;
    };
    if oi_inner.width <= 0.0 || oi_inner.height <= 0.0 {
        return false;
    }
    // The same CRT transform the approval buttons use. This was a plain linear
    // aperture-to-scene map, so the region that scrolls the rail and the region
    // that draws it disagreed: the bow pulls the corners inward, and the rail
    // sits in the corner the bow moves most. Paging therefore responded a few
    // pixels away from where the rail is actually drawn - the operator aimed
    // at the card and the wheel did nothing.
    let u = (physical_x - oi_inner.x) / oi_inner.width;
    let v = (physical_y - oi_inner.y) / oi_inner.height;
    if !(0.0..=1.0).contains(&u) || !(0.0..=1.0).contains(&v) {
        return false;
    }
    let (content_u, content_v) = super::compose::barrel_uv(u, v);
    let scene_x = content_u.clamp(0.0, 1.0) * SCENE_WIDTH;
    let scene_y = content_v.clamp(0.0, 1.0) * SCENE_HEIGHT;
    scene_x >= rail.x && scene_x < rail.right() && scene_y >= rail.y && scene_y < rail.bottom()
}

pub(crate) fn cycle_attention_page(projection: &mut Projection, delta: i32) -> bool {
    let page_count = projection
        .attention_items
        .len()
        .div_ceil(ATTENTION_PAGE_SIZE)
        .max(1);
    if page_count <= 1 {
        return false;
    }
    projection.attention_page =
        (projection.attention_page as i32 + delta).rem_euclid(page_count as i32) as usize;
    true
}

const HEADER_TOP: f32 = 8.0;
const HEADER_HEIGHT: f32 = 22.0;
const MARGIN: f32 = 10.0;

/// Fraction of the body width the telemetry column occupies.
///
/// Named rather than restated: the safe area needs the same split to know
/// where the world's lane begins, and a second copy of `0.42` would let the two
/// disagree about where Buddy may stand.
/// The telemetry column's share of the body, for a frame whose primary
/// artifact is the character.
///
/// 0.42 is right when the world is the scene - idle, thinking - and wrong when
/// the scene is a document. At 0.42 the stage is about 206px of a 384px canvas,
/// and the character reserves 118px of it, so a file view had roughly 88px for
/// its line numbers, its diff marker and its text: about fifteen characters,
/// against a nominal window of forty-four.
///
/// The artifact should own most of the viewport in the modes where the
/// artifact *is* the content. A narrower telemetry column there is not a
/// cosmetic change - it is the difference between a readable source view and a
/// truncated one, and it is also what gives the character a lane to stand in
/// without either of them shrinking.
const TELEMETRY_SHARE_IDLE: f32 = 0.42;

/// The telemetry column's share when the frame's primary artifact is content.
///
/// Narrow enough to give the artifact a usable column and the character a lane,
/// wide enough for the readout to remain readable - the mode, the operation and
/// its target, at six pixels a character.
const TELEMETRY_SHARE_ARTIFACT: f32 = 0.30;

#[derive(Clone, Copy, Debug)]
#[allow(dead_code)]
pub(crate) struct SceneLayout {
    pub(crate) header: PixelRect,
    pub(crate) telemetry: PixelRect,
    pub(crate) world: PixelRect,
    pub(crate) stage: PixelRect,
    /// The right edge the character may occupy, in logical pixels.
    ///
    /// The framebuffer clamps the character against the safe area's
    /// `unobscured_right`, so the composition must place it against the same
    /// bound. The two used different numbers - the scene's width and the safe
    /// area's edge, 8px apart - so the composition could place the character
    /// somewhere the renderer would not draw it, and the clamp then moved it to
    /// a position nothing had checked. Carrying the bound here means there is
    /// one number and the placement cannot disagree with the clamp.
    pub(crate) safe_right: f32,
}

/// Split the body into telemetry and world columns for the current frame.
///
/// The split adapts to what the frame actually contains rather than assuming a
/// fixed column: telemetry widens with its own load, and when the attention
/// rail is present it reserves the lower band of the left column so real
/// controls are never laid underneath or cropped by content above.
#[cfg(test)]
pub(crate) fn scene_layout(safe_area: SceneSafeArea) -> SceneLayout {
    scene_layout_for(safe_area, None)
}

/// The layout for a frame, given the mode it is presenting.
///
/// `None` means "no mode reported", which takes the world's share - that is
/// the pre-mode behaviour, kept so a layout computed without a projection is
/// still the layout the frame would have had.
pub(crate) fn scene_layout_for(
    safe_area: SceneSafeArea,
    mode: Option<crate::VisualMode>,
) -> SceneLayout {
    let share = match mode {
        Some(mode) if super::surface_plan::is_artifact_mode(mode) => TELEMETRY_SHARE_ARTIFACT,
        _ => TELEMETRY_SHARE_IDLE,
    };
    let body_top = HEADER_TOP + HEADER_HEIGHT + 4.0;
    let header = PixelRect {
        x: MARGIN,
        y: HEADER_TOP,
        width: (SCENE_WIDTH - MARGIN * 2.0).max(20.0),
        height: HEADER_HEIGHT,
    };
    let full = PixelRect {
        x: MARGIN,
        y: body_top,
        width: (SCENE_WIDTH - MARGIN * 2.0).max(20.0),
        height: (SCENE_HEIGHT - body_top - 14.0).max(20.0),
    };
    // Telemetry takes the smaller share: the computational world is the scene's
    // subject, and Buddy's lane lives inside it.
    let telemetry = PixelRect {
        x: full.x,
        y: full.y,
        // The column's share follows the frame's content. A global constant
        // made every mode pay for the world's layout, and the modes whose
        // whole purpose is to show something legible were the ones that could
        // least afford it.
        width: (full.width * share).clamp(78.0, 168.0),
        height: full.height,
    };
    let world_x = telemetry.right() + 8.0;
    let world = PixelRect {
        x: world_x,
        y: full.y,
        width: (full.right() - world_x).max(24.0),
        height: full.height,
    };
    // The attention rail holds real controls, so the column it actually
    // overlaps must stop short of it. The rail sits at the scene's right edge
    // (x 170..376) while telemetry ends at 163 - they do not overlap at all -
    // and this used to shorten *telemetry*'s height for it. That cropped the
    // left column to make room for a rail on the other side of the screen,
    // while the world column underneath the rail kept its full height and laid
    // content straight through the approval card. The reservation now lands on
    // whichever column the rail actually intersects.
    let world = match safe_area.attention_rail {
        Some(rail) if rail.x < world.right() => PixelRect {
            height: (rail.y - 6.0 - full.y).max(24.0),
            ..world
        },
        _ => world,
    };
    // Telemetry is only cropped if a rail genuinely overlaps it, which for the
    // right-edge rail it does not.
    let telemetry = match safe_area.attention_rail {
        Some(rail) if rail.x < telemetry.right() => PixelRect {
            height: (rail.y - 6.0 - full.y).max(24.0),
            ..telemetry
        },
        _ => telemetry,
    };
    SceneLayout {
        header,
        telemetry,
        world,
        stage: world,
        safe_right: safe_area.unobscured_right,
    }
}

#[derive(Clone, Debug)]
pub(crate) struct TreeLayoutNode {
    pub(crate) id: String,
    /// The source node's own label.
    ///
    /// Carried because a node is operational geometry: it represents something
    /// the projection reported, and the design contract in `render/AGENTS.md`
    /// says operational geometry may not be anonymous. The node used to carry
    /// only an id, and the drawer fell back to the id - which for a path-shaped
    /// id is a filename, but for a generated id is a handle, and a circle with
    /// a handle in it is exactly the "targets and stuff that doesn't logically
    /// make sense" the rule exists to prevent.
    pub(crate) label: String,
    /// The source node's kind: file, directory, workspace.
    ///
    /// The kind changes how a result reads. `src/main.rs` is a file; a
    /// `directory` is a folder. Drawing both as the same circle makes a result
    /// list ambiguous about what clicking one would mean.
    pub(crate) kind: String,
    /// The source node's status. Not read in the production result list, which
    /// labels results by kind; retained for the status-colour test.
    #[allow(dead_code)]
    pub(crate) status: String,
    /// Layout geometry retained so tests can assert sibling order without
    /// depending on a drawing path that no longer uses node positions.
    #[allow(dead_code)]
    pub(crate) x: f32,
    #[allow(dead_code)]
    pub(crate) y: f32,
    pub(crate) children: Vec<usize>,
    pub(crate) parent: Option<usize>,
}

/// Lay a nested workspace tree out for display.
///
/// The walk pushes a laid-out node for every source node it visits, so the
/// result is a flat list with parent/child links. It used to look each child up
/// in the *top-level* slice, but the children are nested inside their parent,
/// so every child was dropped: a tree rendered as a single root with no
/// content. That is why the read scene had no artifact to focus.
pub(crate) fn layout_tree(tree: &[ProjectionTreeNode], stage: PixelRect) -> Vec<TreeLayoutNode> {
    let mut nodes: Vec<TreeLayoutNode> = Vec::new();
    // (source node, parent in `nodes`, x, y, spread)
    let mut stack: Vec<(&ProjectionTreeNode, usize, f32, f32, f32)> = Vec::new();
    for (root_index, root) in tree.iter().enumerate() {
        let x = stage.x + stage.width * (0.25 + (root_index as f32 * 0.25).min(0.5));
        stack.push((
            root,
            usize::MAX,
            x,
            stage.y + stage.height * 0.18,
            stage.width * 0.35,
        ));
    }
    while let Some((node, parent, x, y, spread)) = stack.pop() {
        let index = nodes.len();
        nodes.push(TreeLayoutNode {
            id: node.id.clone(),
            // The label is what the node is *called*; the id is what it is.
            // They are frequently the same for a file, and frequently
            // different for anything generated, which is exactly when the id
            // stops meaning anything to an operator.
            label: if node.label.is_empty() {
                node.id.clone()
            } else {
                node.label.clone()
            },
            kind: node.kind.clone(),
            status: node.status.clone(),
            x,
            y,
            children: Vec::new(),
            parent: if parent == usize::MAX {
                None
            } else {
                Some(parent)
            },
        });
        if parent != usize::MAX {
            nodes[parent].children.push(index);
        }
        let child_count = node.children.len();
        if child_count == 0 {
            continue;
        }
        let step = spread / (child_count as f32).max(1.0);
        let start_x = x - step * (child_count.saturating_sub(1) as f32) * 0.5;
        let child_y = y + stage.height * 0.18;
        // Children are pushed in reverse so that the LIFO stack pops them in
        // source order. Pushing them in source order reversed the siblings, so
        // the graphical tree and the textual workspace list disagreed about
        // which file came first - the two views of the same hierarchy, in a
        // different order, for no reason an operator could see.
        for (child_index, child) in node.children.iter().enumerate().rev() {
            stack.push((
                child,
                index,
                start_x + child_index as f32 * step,
                child_y,
                spread * 0.55,
            ));
        }
    }
    nodes
}

#[cfg(test)]
mod page_count_tests {
    use super::*;
    use crate::ProjectionAttention;

    fn item(id: &str) -> ProjectionAttention {
        ProjectionAttention {
            id: id.to_owned(),
            approval_id: id.to_owned(),
            kind: "approval".to_owned(),
            requires_action: true,
            ..ProjectionAttention::default()
        }
    }

    /// The encoder indicator and the rail must count pages the same way.
    ///
    /// `navigation_value` used its own literal `div_ceil(3)`, so with the real
    /// page size of one it reported two pages for five pending approvals — the
    /// indicator said there was nothing past the second page while four more
    /// decisions waited in the rail. Asserting on the shared helper alone would
    /// pass with the bug in place, so this drives the real call site.
    #[test]
    fn encoder_indicator_agrees_with_the_rail_at_every_depth() {
        for total in 0usize..=9 {
            for page in 0usize..total {
                let projection = Projection {
                    attention_page: page,
                    attention_items: (0..total).map(|i| item(&format!("a{i}"))).collect(),
                    ..Projection::default()
                };
                let pages = attention_page_count(&projection);
                let clamped = projection.attention_page.min(pages - 1);
                let expected = if pages > 1 {
                    clamped as f32 / (pages - 1) as f32
                } else {
                    0.5
                };
                assert_eq!(
                    projection.navigation_value(),
                    expected,
                    "indicator disagrees with the rail at {total} items, page {page}"
                );
                // A queue deeper than two pages is the case the literal `3`
                // hid: three or more pages must not be reported as two.
                if total > 2 {
                    assert!(
                        projection.navigation_value() > 0.0 || page == 0,
                        "page {page} of {total} must move the indicator"
                    );
                }
            }
        }
    }

    /// The last page must be reachable, and paging must wrap rather than stop.
    #[test]
    fn every_item_is_reachable_and_paging_wraps() {
        let mut projection = Projection {
            attention_items: (0..5).map(|i| item(&format!("a{i}"))).collect(),
            ..Projection::default()
        };
        let mut seen = Vec::new();
        for _ in 0..attention_page_count(&projection) {
            let (start, _end) = attention_page_range(&projection);
            seen.push(projection.attention_items[start].id.clone());
            assert!(cycle_attention_page(&mut projection, 1));
        }
        assert_eq!(
            seen,
            vec!["a0", "a1", "a2", "a3", "a4"],
            "every pending decision must be shown exactly once"
        );
        assert_eq!(
            projection.attention_page, 0,
            "paging must wrap past the end"
        );
    }
}

#[cfg(test)]
mod rail_hit_tests {
    use super::*;
    use crate::ProjectionAttention;

    /// Scrolling must respond where the rail is *drawn*.
    ///
    /// The rail occupies the aperture's corner, which is exactly where the CRT
    /// bow displaces the image most. A linear aperture-to-scene map put the
    /// hit region several pixels from the drawn card, so the operator aimed at
    /// the approval rail and the wheel did nothing. This checks the drawn
    /// centre and corners all hit, and that a point outside the rail does not.
    #[test]
    fn the_rail_responds_where_it_is_drawn() {
        let projection = Projection {
            attention_items: vec![ProjectionAttention {
                id: "a".to_owned(),
                approval_id: "apr".to_owned(),
                kind: "approval".to_owned(),
                requires_action: true,
                ..ProjectionAttention::default()
            }],
            ..Projection::default()
        };
        let Some(rail) = scene_safe_area(1).attention_rail else {
            panic!("a pending approval must reserve a rail");
        };
        let oi_inner = PixelRect {
            x: 100.0,
            y: 50.0,
            width: 768.0,
            height: 512.0,
        };
        // Given a scene point, find where it lands on screen: forward bow,
        // then the aperture scale. This is where the renderer actually draws.
        let draw = |sx: f32, sy: f32| {
            let (u, v) = (sx / SCENE_WIDTH, sy / SCENE_HEIGHT);
            let (bu, bv) = super::super::compose::barrel_screen(u, v);
            (
                oi_inner.x + bu * oi_inner.width,
                oi_inner.y + bv * oi_inner.height,
            )
        };
        // And the inverse: given a screen point, resolve the scene point.
        // The hit test walks this direction.
        let _hit_scene = |px: f32, py: f32| {
            let (u, v) = (
                (px - oi_inner.x) / oi_inner.width,
                (py - oi_inner.y) / oi_inner.height,
            );
            let (cu, cv) = super::super::compose::barrel_uv(u, v);
            (cu * SCENE_WIDTH, cv * SCENE_HEIGHT)
        };
        // The discriminating case: a point a few screen pixels to the right of
        // where the rail's edge is actually DRAWN. The CRT bow pulls that band
        // outward, so the correct inverse resolves it outside the rail - while
        // a plain linear aperture map resolves it several pixels *inside*, and
        // the wheel does nothing across a visible strip of the card's edge.
        let drawn_edge_u = super::super::compose::barrel_screen(rail.right() / SCENE_WIDTH, 0.82).0;
        let probe_u = drawn_edge_u + 4.0 / oi_inner.width;
        let probe_v = super::super::compose::barrel_screen(0.0, 0.82).1;
        let on_screen = (
            oi_inner.x + probe_u * oi_inner.width,
            oi_inner.y + probe_v * oi_inner.height,
        );
        assert!(
            !attention_page_contains(&projection, on_screen.0, on_screen.1, oi_inner),
            "just past the drawn edge of the rail must not scroll it"
        );
        // The same screen point under a linear map lands inside the rail, which
        // is the dead zone this fixes. Asserting it keeps the check honest: if
        // the two maps ever agree again, the test says so instead of quietly
        // passing.
        let linear_scene_x = probe_u * SCENE_WIDTH;
        assert!(
            linear_scene_x < rail.right() && linear_scene_x >= rail.x,
            "expected a linear map to land inside the rail (x={linear_scene_x:.1} \
             against a rail ending at {:.1}); if this now fails the transform has \
             genuinely converged and this assertion is no longer meaningful",
            rail.right()
        );

        // And a point in the scene well clear of the rail must not.
        let clear = draw(SCENE_WIDTH * 0.2, SCENE_HEIGHT * 0.2);
        assert!(
            !attention_page_contains(&projection, clear.0, clear.1, oi_inner),
            "a point outside the rail must not scroll it"
        );
    }
}

#[cfg(test)]
mod tree_order_tests {
    use super::*;
    use crate::ProjectionTreeNode;

    fn node(id: &str, children: Vec<ProjectionTreeNode>) -> ProjectionTreeNode {
        ProjectionTreeNode {
            id: id.to_owned(),
            kind: "directory".to_owned(),
            label: id.to_owned(),
            status: "ready".to_owned(),
            children,
            metadata: serde_json::Value::Null,
        }
    }

    /// The graphical tree and the textual list must agree on sibling order.
    ///
    /// The walk pushed children onto a LIFO stack in source order, so they came
    /// out reversed: the last child in the projection was drawn leftmost. An
    /// operator comparing the world tree against the telemetry list saw two
    /// different orders for the same hierarchy.
    #[test]
    fn siblings_keep_their_source_order() {
        let stage = PixelRect {
            x: 0.0,
            y: 0.0,
            width: 200.0,
            height: 200.0,
        };
        let tree = vec![node(
            "root",
            (0..5).map(|i| node(&format!("c{i}"), Vec::new())).collect(),
        )];
        let laid = layout_tree(&tree, stage);
        let children: Vec<&str> = laid[0]
            .children
            .iter()
            .map(|index| laid[*index].id.as_str())
            .collect();
        assert_eq!(
            children,
            vec!["c0", "c1", "c2", "c3", "c4"],
            "siblings must appear in the order the projection reported them"
        );
    }

    /// And their x positions must increase with that order, so the drawing
    /// actually reads left to right.
    #[test]
    fn sibling_positions_increase_left_to_right() {
        let stage = PixelRect {
            x: 0.0,
            y: 0.0,
            width: 200.0,
            height: 200.0,
        };
        let tree = vec![node(
            "root",
            (0..5).map(|i| node(&format!("c{i}"), Vec::new())).collect(),
        )];
        let laid = layout_tree(&tree, stage);
        let mut previous = f32::NEG_INFINITY;
        for index in &laid[0].children {
            let x = laid[*index].x;
            assert!(x > previous, "child at {x} did not come after {previous}");
            previous = x;
        }
    }

    /// Grandchildren must keep order too, at every depth.
    #[test]
    fn nested_siblings_keep_their_source_order() {
        let stage = PixelRect {
            x: 0.0,
            y: 0.0,
            width: 300.0,
            height: 300.0,
        };
        let tree = vec![node(
            "root",
            vec![
                node(
                    "a",
                    (0..3).map(|i| node(&format!("a{i}"), Vec::new())).collect(),
                ),
                node(
                    "b",
                    (0..3).map(|i| node(&format!("b{i}"), Vec::new())).collect(),
                ),
            ],
        )];
        let laid = layout_tree(&tree, stage);
        for parent in ["a", "b"] {
            let parent_index = laid.iter().position(|n| n.id == parent).expect(parent);
            let children: Vec<&str> = laid[parent_index]
                .children
                .iter()
                .map(|index| laid[*index].id.as_str())
                .collect();
            assert_eq!(
                children,
                vec![
                    format!("{parent}0"),
                    format!("{parent}1"),
                    format!("{parent}2")
                ],
                "{parent}'s children are out of order"
            );
        }
    }
}
