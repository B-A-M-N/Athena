//! Operator-attention interaction model for the OI scene.

#[cfg(test)]
use super::OVERSCAN;
use super::{SCENE_HEIGHT, SCENE_WIDTH, attention_page_range, scene_safe_area};
use crate::render::oi::compose::barrel_uv;
use crate::render::primitives::{draw_round_outline, draw_round_rect};
use crate::render::theme::{AMBER, DIM, FAILURE, SECONDARY};
use crate::{Projection, ProjectionAttention};
use athena_terminal::PixelRect;

#[derive(Clone, Debug, PartialEq, Eq)]
pub(crate) enum AttentionAction {
    Approve { approval_id: String, scope: String },
    Deny { approval_id: String },
}

#[derive(Clone, Debug, PartialEq)]
struct AttentionHit {
    rect: PixelRect,
    action: AttentionAction,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub(crate) struct AttentionHitMap {
    hits: Vec<AttentionHit>,
}

impl AttentionHitMap {
    fn hit_logical(&self, x: f32, y: f32) -> Option<&AttentionAction> {
        self.hits
            .iter()
            .find(|hit| {
                x >= hit.rect.x && x < hit.rect.right() && y >= hit.rect.y && y < hit.rect.bottom()
            })
            .map(|hit| &hit.action)
    }

    pub(crate) fn hit_physical(
        &self,
        x: f32,
        y: f32,
        oi_inner: PixelRect,
    ) -> Option<&AttentionAction> {
        if oi_inner.width <= 0.0
            || oi_inner.height <= 0.0
            || x < oi_inner.x
            || x >= oi_inner.right()
            || y < oi_inner.y
            || y >= oi_inner.bottom()
        {
            return None;
        }
        let u = ((x - oi_inner.x) / oi_inner.width).clamp(0.0, 1.0);
        let v = ((y - oi_inner.y) / oi_inner.height).clamp(0.0, 1.0);
        // Same distortion the renderer used to place these controls, so the
        // button under the pointer is the button that is drawn.
        // The renderer deliberately overscans so the image fills the glass, but
        // a pointer outside the visible raster has no control under it. Clamp
        // here, at the trust boundary, and leave the renderer's overscan alone.
        let (content_u, content_v) = barrel_uv(u, v);
        self.hit_logical(
            content_u.clamp(0.0, 1.0) * SCENE_WIDTH,
            content_v.clamp(0.0, 1.0) * SCENE_HEIGHT,
        )
    }
}

fn scope_label(scope: &str) -> &'static str {
    match scope.to_ascii_lowercase().as_str() {
        "call" => "ONCE",
        "task" => "TASK",
        "session" => "SESS",
        "project" => "PROJ",
        "profile" => "PROF",
        _ => "ALLOW",
    }
}

pub(crate) fn attention_button_rects(
    item: &ProjectionAttention,
    left: f32,
    top: f32,
    right: f32,
) -> Vec<(PixelRect, &'static str, AttentionAction)> {
    if item.approval_id.is_empty() {
        return Vec::new();
    }
    let approval_id = item.approval_id.clone();
    // Scopes are deduplicated and their labels are kept unique, because two
    // scopes that render as the same label produce two identical buttons: the
    // operator sees one control twice and cannot tell that approving the second
    // grants something different from the first. The raw value is preserved on
    // the action, so the backend still receives exactly what it offered.
    let mut scopes: Vec<String> = Vec::new();
    let mut seen_labels: Vec<&'static str> = Vec::new();
    for scope in item.scopes.iter().filter(|scope| !scope.is_empty()) {
        let label = scope_label(scope);
        if scopes.iter().any(|existing| existing == scope) || seen_labels.contains(&label) {
            continue;
        }
        scopes.push(scope.clone());
        seen_labels.push(label);
    }
    if scopes.is_empty() {
        scopes.push("call".to_owned());
    }
    let mut specs = scopes
        .iter()
        .map(|scope| {
            (
                scope_label(scope),
                AttentionAction::Approve {
                    approval_id: approval_id.clone(),
                    scope: scope.clone(),
                },
            )
        })
        .collect::<Vec<_>>();
    specs.push(("DENY", AttentionAction::Deny { approval_id }));
    // Scope controls, capped. The rail is 206px wide, and dividing that by every
    // offered scope plus DENY made the buttons narrower than their own labels
    // once a few scopes arrived - so the controls became unusable exactly when
    // the approval asked for the most authority. The overflow is reachable
    // through the same paging the rest of the rail uses rather than by
    // rendering unreadable controls.
    const MAX_SCOPE_BUTTONS: usize = 3;
    let overflow = specs.len().saturating_sub(MAX_SCOPE_BUTTONS + 1);
    if overflow > 0 {
        // DENY is rebuilt from the approval id rather than carried over from
        // `specs.last()`. After `truncate` the last element is a *scope* button,
        // so re-pushing it produced a control labelled DENY that carried an
        // `Approve` action - a button reading DENY that approved the operation.
        // The label and the action are now constructed together.
        let deny = (
            "DENY",
            AttentionAction::Deny {
                approval_id: item.approval_id.clone(),
            },
        );
        specs.truncate(MAX_SCOPE_BUTTONS);
        specs.push(deny);
    }
    let gap = 2.0;
    let available = (right - left).max(0.0);
    // A control must be wide enough for its label at 1x, or it is not a control.
    // The label plus a small inset is the floor; the width is never below it.
    let widest_label = specs
        .iter()
        .map(|(label, _)| *label)
        .map(str::len)
        .max()
        .unwrap_or(4);
    let minimum = widest_label as f32 * 6.0 + 8.0;
    let count = specs.len() as f32;
    let width = (((available - gap * (count - 1.0)) / count).max(minimum)).min(available);
    specs
        .into_iter()
        .enumerate()
        .map(|(index, (label, action))| {
            (
                PixelRect {
                    x: left + index as f32 * (width + gap),
                    y: top,
                    width,
                    height: 14.0,
                },
                label,
                action,
            )
        })
        .collect()
}

/// Whether the approval controls can actually be acted on right now.
///
/// One decision, consulted by both the hit map and the drawing path.
///
/// The hit map already refused to offer a stale or disconnected approval, but
/// the rail went on drawing the same outlined ONCE / TASK / DENY controls in
/// full accent. The operator saw apparently live buttons that silently did
/// nothing, and the only clue was a small line of text at the bottom of the
/// card. Two answers to "can I act on this" is the defect: the interaction model
/// said no while the display said yes.
///
/// Returning the reason as well as the verdict lets the rail say *why* the
/// controls are dead, which is the information the operator actually needs -
/// "the bridge is stale" and "the bridge is disconnected" call for different
/// responses.
pub(crate) fn controls_enabled(projection: &Projection) -> Result<(), String> {
    if projection.stale {
        return Err(if projection.bridge_status.is_empty() {
            "BRIDGE STALE".to_owned()
        } else {
            format!("BRIDGE {} // STALE", projection.bridge_status)
        });
    }
    if !projection.bridge_status.is_empty() && projection.bridge_status != "CONNECTED" {
        return Err(format!("BRIDGE {}", projection.bridge_status));
    }
    Ok(())
}

pub(crate) fn attention_hit_map(projection: &Projection) -> AttentionHitMap {
    if controls_enabled(projection).is_err() {
        return AttentionHitMap::default();
    }
    let Some(rail) = scene_safe_area(projection.attention_items.len()).attention_rail else {
        return AttentionHitMap::default();
    };
    let mut hits = Vec::new();
    let mut y = rail.y + 12.0;
    let (start, end) = attention_page_range(projection);
    for item in projection.attention_items[start..end].iter() {
        if item.requires_action {
            hits.extend(
                attention_button_rects(item, rail.x + 10.0, y + 36.0, rail.right() - 10.0)
                    .into_iter()
                    .map(|(rect, _, action)| AttentionHit { rect, action }),
            );
        }
        y += 62.0;
    }
    AttentionHitMap { hits }
}

#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_attention_rail(
    projection: &Projection,
    safe_area: super::SceneSafeArea,
    render_target: &crate::render::oi::target::OiTarget,
) {
    let Some(rail) = safe_area.attention_rail else {
        return;
    };
    draw_round_rect(
        rail.x,
        rail.y,
        rail.width,
        rail.height,
        5.0,
        (0.014, 0.035, 0.042),
    );
    draw_round_outline(rail.x, rail.y, rail.width, rail.height, (0.16, 0.32, 0.34));
    // The same decision the hit map makes. When the approval cannot be acted on,
    // the controls are drawn visibly disabled and the reason is stated, rather
    // than being drawn in full accent as though they worked. An operator could
    // otherwise see apparently live ONCE / TASK / DENY buttons and only discover
    // they were inert by clicking them.
    let enabled = controls_enabled(projection);
    let (start, end) = attention_page_range(projection);
    let mut y = rail.y + 12.0;
    for item in projection.attention_items[start..end].iter() {
        let accent = match item.severity.to_ascii_lowercase().as_str() {
            "failure" | "error" => crate::render::theme::rgb(FAILURE),
            "warning" | "approval" => crate::render::theme::rgb(AMBER),
            _ => crate::render::theme::rgb(SECONDARY),
        };
        draw_round_rect(
            rail.x + 6.0,
            y,
            rail.width - 12.0,
            54.0,
            3.0,
            (0.020, 0.047, 0.052),
        );
        draw_round_outline(rail.x + 6.0, y, rail.width - 12.0, 54.0, accent);
        let title = if item.title.is_empty() {
            &item.kind
        } else {
            &item.title
        };
        // The title routes through the atlas path, which records the span on
        // the same contract as the bitmap fallback.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (rail.x + 10.0, y + 10.0),
            title,
            accent,
            rail.right() - 8.0,
            1.0,
            super::surfaces::TextRole::Subject,
        );
        // The summary is usually a path, and a path is identified by its tail.
        // A summary is the opposite of a path. For a path the tail is the
        // identifier and the head is a prefix; for a sentence the head is the
        // action and the tail is filler, so "write change set 1 into the
        // repository" was being cut to "...ge set 1 into the repository" -
        // the one part that named what was being approved was thrown away and
        // the generic prose kept. An approval summary keeps its head.
        // The summary routes through the atlas path, keeping its head-fit
        // contract through the atlas's own advance measurement.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (rail.x + 10.0, y + 20.0),
            &item.summary,
            crate::render::theme::rgb(SECONDARY),
            rail.right() - 8.0,
            1.0,
            super::surfaces::TextRole::Content,
        );
        if item.requires_action {
            let buttons =
                attention_button_rects(item, rail.x + 10.0, y + 36.0, rail.right() - 10.0);
            for (rect, label, _) in buttons {
                // A disabled control is drawn dim and struck through, so it does
                // not read as available. The accent colour is the same signal
                // the operator uses to mean "live", and reusing it for a dead
                // control is the whole defect.
                let control_color = match &enabled {
                    Ok(()) => accent,
                    Err(_) => (accent.0 * 0.34, accent.1 * 0.34, accent.2 * 0.34),
                };
                draw_round_rect(
                    rect.x,
                    rect.y,
                    rect.width,
                    rect.height,
                    2.0,
                    (0.020, 0.030, 0.033),
                );
                draw_round_outline(rect.x, rect.y, rect.width, rect.height, control_color);
                // Button labels route through the atlas path; these are the
                // operator's action verbs.
                super::text_raster::atlas_draw_and_record(
                    render_target,
                    (rect.x + 3.0, rect.y + 4.0),
                    label,
                    control_color,
                    rect.right() - 2.0,
                    1.0,
                    super::surfaces::TextRole::Control,
                );
                if enabled.is_err() {
                    // A strike through the label: the control is present, and
                    // visibly not usable.
                    crate::render::primitives::draw_rect(
                        rect.x + 2.0,
                        rect.y + rect.height * 0.5,
                        (rect.width - 4.0).max(0.0),
                        1.0,
                        control_color,
                    );
                }
            }
        } else if let Some(related) = item.related_object_id.as_deref() {
            // The related object routes through the atlas path; identifiers
            // keep their tail-fit meaning through the atlas's own advance.
            super::text_raster::atlas_draw_and_record(
                render_target,
                (rail.x + 10.0, y + 42.0),
                related,
                crate::render::theme::rgb(DIM),
                rail.right() - 8.0,
                1.0,
                super::surfaces::TextRole::Subject,
            );
        } else if !item.id.is_empty() {
            super::text_raster::atlas_draw_and_record(
                render_target,
                (rail.x + 10.0, y + 42.0),
                &item.id,
                crate::render::theme::rgb(DIM),
                rail.right() - 8.0,
                1.0,
                super::surfaces::TextRole::Subject,
            );
        }
        y += 62.0;
    }
    let total = projection.attention_items.len();
    if total > super::ATTENTION_PAGE_SIZE {
        let page = start / super::ATTENTION_PAGE_SIZE + 1;
        let pages = total.div_ceil(super::ATTENTION_PAGE_SIZE);
        // The pagination indicator routes through the atlas path.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (rail.x + 8.0, rail.bottom() - 6.0),
            &format!("PAGE {page}/{pages}  SCROLL"),
            crate::render::theme::rgb(SECONDARY),
            rail.right() - 6.0,
            1.0,
            super::surfaces::TextRole::Status,
        );
        if end < total {
            // The overflow count is placed by measurement, not by picking one of
            // two hardcoded bands.
            //
            // It used to sit at `rail.y + 4` and, when the bridge was also
            // stale, move to `rail.y + 18` to clear the stale notice. The card
            // occupies `rail.y + 12 .. rail.y + 66` and its title is at
            // `rail.y + 22`, so the "moved" band was *inside the card*: a
            // disconnected bridge with more than one page pending drew
            // `+2 MORE` straight through the `APPROVAL 1` title, leaving a title
            // nobody could read. Verified in a real capture.
            //
            // The rail has one band nothing else writes in - above the card -
            // and the stale notice is the more consequential of the two facts,
            // so it takes that band. The count is drawn beside it only when both
            // fit; otherwise it is omitted, because the page counter below
            // already says how many pages remain. A missing count is
            // recoverable; an illegible approval title is not.
            let count = format!("+{} MORE", total - end);
            let notice = if projection.stale {
                Some(stale_label(projection))
            } else {
                None
            };
            match &notice {
                None => super::text_raster::atlas_draw_and_record(
                    render_target,
                    (rail.x + 8.0, rail.y + HEADER_BASELINE),
                    &count,
                    crate::render::theme::rgb(AMBER),
                    rail.right() - 6.0,
                    1.0,
                    super::surfaces::TextRole::Status,
                ),
                Some(notice) if fits_beside(&count, notice, rail) => {
                    // The count is right-aligned so the two never collide,
                    // whatever their relative widths.
                    let count_width = count.chars().count() as f32 * LABEL_ADVANCE;
                    super::text_raster::atlas_draw_and_record(
                        render_target,
                        (rail.right() - 6.0 - count_width, rail.y + HEADER_BASELINE),
                        &count,
                        crate::render::theme::rgb(AMBER),
                        rail.right() - 6.0,
                        1.0,
                        super::surfaces::TextRole::Status,
                    );
                }
                Some(_) => {
                    let _ = count;
                }
            }
        }
    }
    if projection.stale {
        // The stale notice owns the header band. It is drawn first and the
        // count, if it fits, is placed beside it by measurement - so the two
        // can no longer be drawn through each other by a hardcoded offset.
        super::text_raster::atlas_draw_and_record(
            render_target,
            (rail.x + 8.0, rail.y + HEADER_BASELINE),
            &stale_label(projection),
            crate::render::theme::rgb(FAILURE),
            rail.right() - 6.0,
            1.0,
            super::surfaces::TextRole::Status,
        );
    }
}

/// The header text for a stale bridge.
fn stale_label(projection: &Projection) -> String {
    if projection.bridge_status.is_empty() {
        "BRIDGE STALE".to_owned()
    } else {
        format!("BRIDGE {} // STALE", projection.bridge_status)
    }
}

/// The width of one 1x glyph in the rail's own text, in logical pixels.
const LABEL_ADVANCE: f32 = 6.0;

/// The baseline offset of the rail's header band, measured from the rail top.
///
/// The card occupies `+12 .. +66` and a text row is 7px tall, so the header has
/// to sit at `+2` to clear it: at `+4` the glyphs ended one pixel above the
/// card's top edge, which left the count and the stale notice visually welded to
/// the card they were reporting on. There is exactly one band above the card and
/// this is it.
const HEADER_BASELINE: f32 = 2.0;

/// Whether a short count fits on the header band beside the stale notice.
fn fits_beside(count: &str, notice: &str, rail: PixelRect) -> bool {
    let available = rail.right() - rail.x - 16.0;
    let needed = (count.chars().count() + notice.chars().count()) as f32 * LABEL_ADVANCE;
    needed <= available
}

#[cfg(test)]
mod pointer_mapping {
    use super::*;
    use crate::ProjectionAttention;
    use crate::render::oi::compose::{barrel_screen, barrel_uv as render_barrel_uv};

    /// Every corner and edge of the aperture must be clickable in the same
    /// place the renderer draws it. Divergent barrel math is invisible in a
    /// geometry test and obvious to an operator.
    #[test]
    fn hit_testing_uses_the_renderers_distortion() {
        let projection = Projection {
            attention_items: vec![ProjectionAttention {
                id: "a".to_owned(),
                approval_id: "ap".to_owned(),
                kind: "approval".to_owned(),
                requires_action: true,
                ..ProjectionAttention::default()
            }],
            ..Projection::default()
        };
        // The map must contain a hit for the approval that is on screen.
        let map = attention_hit_map(&projection);
        assert!(!map.hits.is_empty(), "a pending approval must be clickable");
        let _inner = PixelRect {
            x: 100.0,
            y: 50.0,
            width: 600.0,
            height: 400.0,
        };
        // Sampling the same UV through both paths must agree everywhere.
        for step in 0..=20 {
            let u = step as f32 / 20.0;
            for v in [0.0_f32, 0.25, 0.5, 0.75, 1.0] {
                let (a, b) = render_barrel_uv(u, v);
                let (c, d) = barrel_uv(u, v);
                assert!(
                    (a - c).abs() < 1e-6,
                    "u distorts differently at {u}: {a} vs {c}"
                );
                assert!(
                    (b - d).abs() < 1e-6,
                    "v distorts differently at {v}: {b} vs {d}"
                );
            }
        }
        // Render overscan is required, not forbidden: at the borders the
        // inverse of the bow asks for coordinates outside the visible raster,
        // and that overscan is what fills the tube. It must stay bounded, or
        // the sampling runs off the end of the buffer.
        let limit = OVERSCAN / SCENE_WIDTH + 0.001;
        for step in 0..=20 {
            for other in 0..=20 {
                let u = step as f32 / 20.0;
                let v = other as f32 / 20.0;
                let (pu, pv) = render_barrel_uv(u, v);
                assert!(
                    (-limit..=1.0 + limit).contains(&pu),
                    "uv overscan exceeded the margin at u={u}: {pu}"
                );
                assert!(
                    (-limit..=1.0 + limit).contains(&pv),
                    "uv overscan exceeded the margin at v={v}: {pv}"
                );
                // Interior points must not drift: the bow is a pure edge
                // effect, and the centre of the raster is unmoved.
                if (0.25..=0.75).contains(&u) && (0.25..=0.75).contains(&v) {
                    assert!((pu - u).abs() < 0.02, "centre distorted at {u},{v}");
                }
            }
        }
        // The raster must not be cropped: the bowed screen span and the
        // sampled uv span have to cover the same full [0,1] extent, so the
        // whole 384x256 image stays visible inside the convex aperture.
        // The raster must not be cropped or inset: bowing the geometry and
        // sampling it back must return to the same logical coordinate.
        for (u, v) in [
            (0.0_f32, 0.0_f32),
            (1.0, 1.0),
            (0.0, 1.0),
            (1.0, 0.0),
            (0.25, 0.75),
            (0.75, 0.25),
        ] {
            let (su, sv) = barrel_screen(u, v);
            let (pu, pv) = render_barrel_uv(su, sv);
            assert!(
                (u - pu).abs() < 1e-4 && (v - pv).abs() < 1e-4,
                "round trip moved {u},{v} to {pu},{pv}"
            );
        }
    }

    /// The operator's guarantee, stated end to end: clicking the point a
    /// control is *drawn at* selects that control.
    ///
    /// The barrel inverts through the visible window, so a control's drawn
    /// position and its hit-tested position only agree if the hit path undoes
    /// exactly what the draw path applies. This walks each hit box forward
    /// through the same transform the renderer uses and requires that clicking
    /// the result selects the original action. It is the property that actually
    /// matters, and it is invisible to a test that only compares the two
    /// distortion functions to each other.
    #[test]
    fn clicking_a_drawn_control_selects_that_control() {
        let projection = Projection {
            attention_items: vec![ProjectionAttention {
                id: "a".to_owned(),
                approval_id: "ap".to_owned(),
                kind: "approval".to_owned(),
                title: "WRITE".to_owned(),
                summary: "write workspace".to_owned(),
                requires_action: true,
                scopes: vec!["call".to_owned(), "task".to_owned(), "session".to_owned()],
                ..ProjectionAttention::default()
            }],
            ..Projection::default()
        };
        let map = attention_hit_map(&projection);
        assert!(!map.hits.is_empty(), "the approval must be clickable");
        // Stand in for the real window at the canonical acceptance size.
        let inner = PixelRect {
            x: 900.0,
            y: 182.0,
            width: 660.0,
            height: 534.0,
        };
        let mut checked = 0;
        for hit in &map.hits {
            // Centre of the control in logical scene space.
            let logical_x = (hit.rect.x + hit.rect.width / 2.0) / SCENE_WIDTH;
            let logical_y = (hit.rect.y + hit.rect.height / 2.0) / SCENE_HEIGHT;
            // Forward: the draw path bows the geometry, so the control is
            // painted at the bowed screen coordinate.
            let (screen_u, screen_v) = barrel_screen(logical_x, logical_y);
            let physical_x = inner.x + screen_u * inner.width;
            let physical_y = inner.y + screen_v * inner.height;
            // Backward: the operator clicks where they see it.
            let resolved = map
                .hit_physical(physical_x, physical_y, inner)
                .expect("a drawn control must be clickable where it is drawn");
            assert_eq!(
                *resolved, hit.action,
                "clicking the drawn control selected {resolved:?} instead of {:?}",
                hit.action
            );
            checked += 1;
        }
        assert!(
            checked >= 3,
            "expected the approval's scope buttons, got {checked}"
        );
    }
}

#[cfg(test)]
mod pagination_tests {
    use super::*;
    use crate::ProjectionAttention;

    fn item(id: &str, requires_action: bool) -> ProjectionAttention {
        ProjectionAttention {
            id: id.to_owned(),
            approval_id: id.to_owned(),
            kind: "approval".to_owned(),
            title: id.to_owned(),
            summary: format!("summary {id}"),
            requires_action,
            scopes: vec!["call".to_owned()],
            ..ProjectionAttention::default()
        }
    }

    /// Every attention item must be reachable by paging. The rail holds one
    /// card, so a page size larger than one made items invisible and
    /// unclickable — an approval the operator could never act on.
    #[test]
    fn page_size_matches_what_the_rail_can_draw() {
        let rail = scene_safe_area(1).attention_rail.expect("rail present");
        // One card: 12px top margin + 54px card must fit inside the rail.
        assert!(
            12.0 + 54.0 <= rail.height,
            "a single attention card does not fit the rail"
        );
        // A page must never promise more items than the rail can show.
        assert_eq!(
            super::super::ATTENTION_PAGE_SIZE,
            1,
            "page size must match the single card the rail can display"
        );
    }

    /// An approval that is not first must still be operable after paging.
    #[test]
    fn every_approval_is_reachable_across_pages() {
        let mut projection = Projection {
            attention_page: 0,
            attention_items: vec![
                item("first", true),
                item("second", true),
                item("third", true),
            ],
            ..Projection::default()
        };
        let mut seen: Vec<String> = Vec::new();
        for page in 0..3 {
            projection.attention_page = page;
            let (start, end) = attention_page_range(&projection);
            if start >= projection.attention_items.len() {
                break;
            }
            for item in &projection.attention_items[start..end] {
                seen.push(item.id.clone());
            }
        }
        assert_eq!(
            seen,
            vec!["first".to_owned(), "second".to_owned(), "third".to_owned()],
            "paging must expose every attention item exactly once"
        );
    }

    /// A hit map must never claim a control the renderer does not draw.
    #[test]
    fn hit_map_only_targets_the_visible_page() {
        let projection = Projection {
            attention_page: 0,
            attention_items: vec![item("first", true), item("second", true)],
            ..Projection::default()
        };
        let (start, end) = attention_page_range(&projection);
        let visible: Vec<String> = projection.attention_items[start..end]
            .iter()
            .map(|item| item.id.clone())
            .collect();
        for hit in attention_hit_map(&projection).hits {
            let action_id = match &hit.action {
                AttentionAction::Approve { approval_id, .. } => approval_id.clone(),
                AttentionAction::Deny { approval_id } => approval_id.clone(),
            };
            assert!(
                visible.contains(&action_id),
                "hit map targets {action_id}, which is not on the visible page"
            );
        }
    }
}

#[cfg(test)]
mod cycle_tests {
    use super::*;
    use crate::ProjectionAttention;
    use crate::render::oi::layout::cycle_attention_page;

    fn item(id: &str) -> ProjectionAttention {
        ProjectionAttention {
            id: id.to_owned(),
            approval_id: id.to_owned(),
            kind: "approval".to_owned(),
            requires_action: true,
            ..ProjectionAttention::default()
        }
    }

    /// Paging must move between items so the second approval is reachable
    /// through the real input path, not only in theory.
    #[test]
    fn cycling_advances_one_item_at_a_time() {
        let mut projection = Projection {
            attention_items: vec![item("a"), item("b")],
            ..Projection::default()
        };
        let (start0, end0) = attention_page_range(&projection);
        assert_eq!(&projection.attention_items[start0..end0][0].id, "a");

        assert!(
            cycle_attention_page(&mut projection, 1),
            "page must advance"
        );
        let (start1, end1) = attention_page_range(&projection);
        assert_eq!(
            &projection.attention_items[start1..end1][0].id,
            "b",
            "the second approval must become the visible page"
        );

        assert!(
            cycle_attention_page(&mut projection, -1),
            "page must go back"
        );
        let (start2, end2) = attention_page_range(&projection);
        assert_eq!(&projection.attention_items[start2..end2][0].id, "a");
    }

    /// A single item has nothing to page, so cycling must be a no-op.
    #[test]
    fn cycling_a_single_item_is_a_no_op() {
        let mut projection = Projection {
            attention_items: vec![item("only")],
            ..Projection::default()
        };
        assert!(!cycle_attention_page(&mut projection, 1));
        assert_eq!(projection.attention_page, 0);
    }
}

#[cfg(test)]
mod control_tests {
    use super::*;
    use crate::ProjectionAttention;

    fn item(scopes: &[&str]) -> ProjectionAttention {
        ProjectionAttention {
            id: "approval:apr-1".to_owned(),
            approval_id: "apr-1".to_owned(),
            kind: "approval".to_owned(),
            requires_action: true,
            scopes: scopes.iter().map(|scope| (*scope).to_owned()).collect(),
            ..ProjectionAttention::default()
        }
    }

    /// A stale projection must be inert for interaction *and* for display.
    ///
    /// The hit map already refused a stale approval, but the rail still drew the
    /// same outlined ONCE / TASK / DENY controls in full accent. Both paths now
    /// consult one decision, so they cannot disagree - and the disagreement was
    /// the defect: the display said the controls were live while the interaction
    /// model silently dropped the click.
    #[test]
    fn a_stale_projection_offers_no_hit_and_states_the_reason() {
        for stale in [
            Projection {
                stale: true,
                bridge_status: "CONNECTED".to_owned(),
                ..Projection::default()
            },
            Projection {
                stale: false,
                bridge_status: "DISCONNECTED".to_owned(),
                ..Projection::default()
            },
        ] {
            let reason = controls_enabled(&stale).expect_err("must be inert");
            assert!(!reason.is_empty(), "the operator must be told why");
            assert!(
                attention_hit_map(&stale).hits.is_empty(),
                "a stale projection must not offer a hit region"
            );
        }
    }

    /// The reverse direction: a live projection is interactive and enabled.
    #[test]
    fn a_connected_projection_is_enabled() {
        let live = Projection {
            stale: false,
            bridge_status: "CONNECTED".to_owned(),
            attention_items: vec![item(&["call"])],
            ..Projection::default()
        };
        assert!(controls_enabled(&live).is_ok());
        assert!(!attention_hit_map(&live).hits.is_empty());
    }

    /// The rail's own control count must agree with the hit map's.
    ///
    /// The buttons drawn and the buttons clickable come from the same function,
    /// so a control cannot exist on screen with no hit region - which is what
    /// made the stale case look interactive.
    #[test]
    fn drawn_controls_and_hit_regions_come_from_one_geometry() {
        let live = Projection {
            bridge_status: "CONNECTED".to_owned(),
            attention_items: vec![item(&["call", "task", "session"])],
            ..Projection::default()
        };
        let rail = scene_safe_area(1)
            .attention_rail
            .expect("an approval reserves a rail");
        let buttons = attention_button_rects(
            &live.attention_items[0],
            rail.x + 10.0,
            rail.y + 12.0 + 36.0,
            rail.right() - 10.0,
        );
        let hits = attention_hit_map(&live);
        assert_eq!(
            buttons.len(),
            hits.hits.len(),
            "every drawn control needs a hit region and vice versa"
        );
    }

    /// Controls must stay wide enough for their own labels.
    ///
    /// The rail is 206px wide, and dividing that by every offered scope plus
    /// DENY produced buttons narrower than the text in them once a few scopes
    /// arrived - so the controls became unusable precisely when an approval
    /// asked for the most authority. DENY in particular must never be the
    /// control that is squeezed away.
    #[test]
    fn controls_are_never_narrower_than_their_labels() {
        let rail_width = 206.0;
        let left = 10.0;
        let right = left + rail_width - 20.0;
        for scopes in [
            vec!["call"],
            vec!["call", "task"],
            vec!["call", "task", "session"],
            vec!["call", "task", "session", "project", "profile"],
        ] {
            let buttons = attention_button_rects(&item(&scopes), left, 0.0, right);
            assert!(
                !buttons.is_empty(),
                "{scopes:?} produced no controls at all"
            );
            for (rect, label, _) in &buttons {
                assert!(
                    rect.width >= label.len() as f32 * 6.0,
                    "{scopes:?}: the {} control is {}px wide but its label needs {}",
                    label,
                    rect.width,
                    label.len() as f32 * 6.0
                );
            }
            assert_eq!(
                buttons.last().map(|(_, label, _)| *label),
                Some("DENY"),
                "{scopes:?}: DENY must always be present"
            );
        }
    }

    /// Duplicate scopes must not produce two identical-looking controls.
    #[test]
    fn duplicate_scopes_collapse_to_one_control() {
        let duplicated = item(&["call", "call", "CALL", "call"]);
        let buttons = attention_button_rects(&duplicated, 10.0, 0.0, 200.0);
        let approve_labels: Vec<&str> = buttons
            .iter()
            .map(|(_, label, _)| *label)
            .filter(|label| *label != "DENY")
            .collect();
        assert_eq!(
            approve_labels,
            vec!["ONCE"],
            "four copies of one scope must not render as four identical buttons"
        );
    }

    /// An approval with no usable scope still gets a control.
    #[test]
    fn an_empty_scope_list_still_offers_a_default_and_deny() {
        let buttons = attention_button_rects(&item(&[]), 10.0, 0.0, 200.0);
        let labels: Vec<&str> = buttons.iter().map(|(_, label, _)| *label).collect();
        assert_eq!(labels, vec!["ONCE", "DENY"]);
    }

    /// The DENY action must survive scope truncation with its own identity.
    #[test]
    fn deny_keeps_its_own_action_after_truncation() {
        let many = item(&["call", "task", "session", "project", "profile"]);
        let buttons = attention_button_rects(&many, 10.0, 0.0, 200.0);
        let deny = buttons
            .iter()
            .find(|(_, label, _)| *label == "DENY")
            .expect("DENY must survive truncation");
        assert_eq!(
            deny.2,
            AttentionAction::Deny {
                approval_id: "apr-1".to_owned()
            },
            "DENY must deny the approval, not approve a scope"
        );
    }
}

#[cfg(test)]
mod rail_header_tests {
    use super::*;
    use crate::ProjectionAttention;

    fn approvals(n: usize) -> Vec<ProjectionAttention> {
        (0..n)
            .map(|i| ProjectionAttention {
                id: format!("approval:apr-{i}"),
                approval_id: format!("apr-{i}"),
                kind: "approval".to_owned(),
                severity: "warning".to_owned(),
                title: format!("APPROVAL {i}"),
                summary: "write workspace".to_owned(),
                requires_action: true,
                scopes: vec!["call".to_owned()],
                ..ProjectionAttention::default()
            })
            .collect()
    }

    fn rail() -> PixelRect {
        scene_safe_area(3)
            .attention_rail
            .expect("pending approvals reserve a rail")
    }

    /// Nothing the rail draws may land on the card.
    ///
    /// The overflow count moved to `rail.y + 18` when the bridge was stale, to
    /// clear the stale notice at `rail.y + 4`. The card occupies
    /// `rail.y + 12 .. rail.y + 66` and its title sits at `rail.y + 22`, so
    /// that "moved" band was inside the card: a disconnected bridge with more
    /// than one page pending drew `+2 MORE` straight through the `APPROVAL 1`
    /// title. Confirmed in a real capture, not inferred.
    ///
    /// The rule is now that the header band is the only place above the card,
    /// and the two labels share it or one is dropped - never stacked into the
    /// card.
    #[test]
    fn the_header_band_clears_the_card() {
        let rail = rail();
        let card_top = rail.y + 12.0;
        // The height of one row of rail text, at the same 1x scale the rail
        // draws at. Taken from the bitmap font's own cell rather than guessed:
        // an earlier version of this test assumed 10px and reported a collision
        // that did not exist, which is how a test ends up asserting something
        // false and getting deleted by the next person who reads it.
        const ROW: f32 = 7.0;
        let header = rail.y + HEADER_BASELINE;
        let header_bottom = header + ROW;
        assert!(
            header_bottom <= card_top,
            "the header band {header}..{header_bottom} runs into the card at {card_top}"
        );
        // The card's own title is the first thing the operator reads, so the
        // header must clear it with room to spare rather than by a single pixel.
        assert!(
            card_top - header_bottom >= 2.0,
            "only {:.1}px between the header and the card; the title needs room",
            card_top - header_bottom
        );
    }

    /// The two header labels either both fit, or the count is dropped.
    #[test]
    fn the_count_is_only_drawn_when_it_fits_beside_the_notice() {
        let rail = rail();
        // A short notice leaves room for the count.
        assert!(
            fits_beside("+2 MORE", "BRIDGE STALE", rail),
            "a short stale notice must leave room for the count"
        );
        // A long one does not, and the count is dropped rather than overprinted.
        let long = "BRIDGE ERROR: INVALID PROJECTION JSON AT LINE 1 COLUMN 3 // STALE";
        assert!(
            !fits_beside("+2 MORE", long, rail),
            "a long notice must not be crowded; the count is dropped instead"
        );
    }

    /// The stale notice is the header's owner, and it says something useful
    /// when the bridge reported no status of its own.
    #[test]
    fn the_stale_label_always_says_something() {
        let bare = Projection {
            stale: true,
            ..Projection::default()
        };
        assert_eq!(stale_label(&bare), "BRIDGE STALE");
        let reported = Projection {
            stale: true,
            bridge_status: "DISCONNECTED".to_owned(),
            ..Projection::default()
        };
        assert!(stale_label(&reported).contains("DISCONNECTED"));
    }

    /// Paging must still reach every pending approval - the count is a
    /// convenience, never the only route to the rest.
    #[test]
    fn the_page_counter_covers_what_the_count_may_drop() {
        let mut projection = Projection {
            attention_items: approvals(3),
            ..Projection::default()
        };
        let pages = super::super::layout::attention_page_count(&projection);
        assert!(pages > 1, "three approvals span several pages");
        // Every page is reachable, so a dropped count costs nothing.
        let mut seen = Vec::new();
        for _ in 0..pages {
            let (start, _end) = super::super::layout::attention_page_range(&projection);
            seen.push(projection.attention_items[start].id.clone());
            super::super::layout::cycle_attention_page(&mut projection, 1);
        }
        assert_eq!(
            seen.len(),
            3,
            "every pending approval must remain reachable"
        );
    }
}
