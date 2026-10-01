//! Shared scene composition for the OI.
//!
//! Buddy and the live information are laid out together here. The scene is a
//! constrained 384x256 environment whose information requirements change every
//! frame, so Buddy's home is derived from the measured stage and the content
//! that actually occupies it, not from a table of per-mode coordinates.
//!
//! The composition owns three decisions and nothing else:
//!
//! * which regions are reserved, and how consequential each one is;
//! * where Buddy's stable home is, expressed relative to the measured stage;
//! * how much ambient motion the frame can afford.
//!
//! Collision truth stays in `motion::buddy_anchor_is_clear`. This module
//! produces anchors that satisfy it, so there is one authority for "is this
//! position legal" rather than two that can disagree.

use super::layout::SceneLayout;
use super::placement::buddy_placement;
use super::{SCENE_HEIGHT, SCENE_WIDTH};
use crate::Projection;
use athena_terminal::PixelRect;

use super::geometry::BuddyExtent;

/// How much a reserved region outranks decorative staging.
///
/// This is a *classification*, not a ranking. The previous version derived
/// `PartialOrd` and filtered reservations with `region.priority <= required`,
/// which made the meaning of the enum's declaration order load-bearing: a slot
/// that "clears priority P" silently meant "may overlap everything ranked
/// below P". Two separate bugs came from that reading being wrong in opposite
/// directions, and the enum's ordering made the mistake easy to reintroduce
/// without any compiler help.
///
/// The rules are now stated where they are enforced, in terms of what may be
/// displaced:
///
/// * `Actionable` and `Diagnostic` are clearance regions on *every* pass. A
///   position that overlaps either is never returned, at any relaxation level.
/// * Only `Ambient` content may be overlapped, and only as a last resort.
///
/// There is deliberately no third relaxation level. The old search had a
/// fallback that could return an unchecked position, which in a crowded failure
/// scene is precisely the position that covers the thing the operator is trying
/// to read.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum ContentPriority {
    /// Supporting operational context. The only thing that may be overlapped.
    Ambient,
    /// Something failed, or is the readout the failure is read in.
    /// Never overlapped.
    Diagnostic,
    /// Approvals and authorization controls. Never overlapped.
    Actionable,
}

impl ContentPriority {
    /// True when content of this class may be overlapped to make room.
    ///
    /// The single place the "what may give way" question is answered. Every
    /// search pass asks this rather than comparing discriminants, so a new
    /// class cannot be added that is accidentally tradable by virtue of where
    /// it sits in the enum.
    pub(crate) fn is_displaceable(self) -> bool {
        matches!(self, ContentPriority::Ambient)
    }
}

/// A measured region of the scene that Buddy's footprint must respect.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct ReservedRegion {
    pub(crate) rect: PixelRect,
    pub(crate) priority: ContentPriority,
}

/// The outcome of resolving Buddy's home for one frame.
///
/// The old search returned a bare `(f32, f32)`, which made "I found a legal
/// slot" and "I ran out of room and returned something anyway" the same type -
/// so a caller could not tell a safe position from an unchecked one, and the
/// drawing path had no way to adapt. Both are representable here, and the third
/// case is a real answer rather than a silent failure.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) enum BuddyPlacement {
    /// A slot clear of everything, at the character's full size.
    Full {
        centre: (f32, f32),
        /// Always 1.0. Present so every variant answers the same questions.
        scale: f32,
    },
    /// A slot that is legal only for a smaller character, or that displaces
    /// ambient content. The scene renders the character at `scale`.
    Compact {
        centre: (f32, f32),
        scale: f32,
        /// How much ambient staging the position displaces.
        ///
        /// Zero by construction for a scale-only compaction, and the tiebreak
        /// among otherwise-equal slots.
        ambient_overlaps: usize,
    },
    /// The scene has no legal position for the character at any size.
    ///
    /// The scene must adapt rather than obscure. The character is not drawn
    /// over content the operator must read; the content is what survives.
    NoRoom,
}

impl BuddyPlacement {
    /// Where the character is drawn, if anywhere.
    pub(crate) fn centre(self) -> Option<(f32, f32)> {
        match self {
            Self::Full { centre, .. } | Self::Compact { centre, .. } => Some(centre),
            Self::NoRoom => None,
        }
    }

    /// The fraction of full size the character is drawn at.
    ///
    /// This is the scene's adaptation lever. The character is 119x145 as
    /// measured, and the only space an approval scene leaves free is 203x124 -
    /// so a pending approval makes a full-size character geometrically
    /// impossible, not merely awkward. Shrinking the character is what lets the
    /// scene keep both the operator's attention on the card and Athena visibly
    /// present in it, which is the intended reading: yielding, not vanishing.
    pub(crate) fn scale(self) -> f32 {
        match self {
            Self::Full { scale, .. } | Self::Compact { scale, .. } => scale,
            Self::NoRoom => 1.0,
        }
    }

    /// True when the position is legal: it overlaps nothing consequential.
    #[allow(dead_code)]
    pub(crate) fn is_legal(self) -> bool {
        !matches!(self, Self::NoRoom)
    }
}

/// The character's presentation mode for this frame (audit items 23-25).
///
/// Each presence defines a *preferred perceptual size range*, not merely
/// another rung on a shrink ladder. The previous scale ladder made the
/// character a layout object that shrank whenever content happened to appear,
/// which guaranteed "small blob because there happened to be text".
///
/// A presence instead says what the character is in this scene: the hero of an
/// idle frame, a companion beside working content, a peripheral figure yielding
/// to an approval card, or hidden when the artifact is expanded. The placement
/// search then finds a slot that honours that presence rather than simply
/// offering smaller and smaller versions of the same figure.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub(crate) enum BuddyPresence {
    /// The character is the scene's subject: idle, thinking.
    Hero,
    /// The character shares the frame with working content.
    Companion,
    /// The character yields to an approval card or diagnostic.
    Peripheral,
    /// The character is not drawn: expanded artifact.
    Hidden,
}

impl BuddyPresence {
    /// The presence for a visual mode, from the audit's own table.
    pub(crate) fn for_mode(mode: &str) -> Self {
        match mode.to_ascii_lowercase().as_str() {
            "idle" | "think" => Self::Hero,
            "search" | "read" | "code" | "execute" | "generate" | "respond" | "test" | "verify"
            | "failure" | "recover" | "success" => Self::Companion,
            "approval" => Self::Peripheral,
            _ => Self::Companion,
        }
    }

    /// The preferred scale range (minimum, maximum) for this presence.
    ///
    /// The placement search honours the minimum: a Hero is never offered a
    /// compact scale, and a Peripheral yields without becoming a blob.
    pub(crate) fn scale_range(self) -> (f32, f32) {
        match self {
            Self::Hero => (1.0, 1.0),
            Self::Companion => (0.74, 1.0),
            Self::Peripheral => (0.66, 0.74),
            Self::Hidden => (0.0, 0.0),
        }
    }
}

/// One composed frame: the reservations, Buddy's home, and scene density.
#[derive(Clone, Debug)]
pub(crate) struct SceneComposition {
    pub(crate) regions: Vec<ReservedRegion>,
    pub(crate) placement: BuddyPlacement,
    /// The character's presentation mode for this frame. Consumed by the
    /// placement search and by the visual acceptance gate.
    #[allow(dead_code)]
    pub(crate) presence: BuddyPresence,
    pub(crate) density: f32,
    /// The same plan the scene drawers consume. Carried by the frame so a
    /// drawer cannot derive a competing rectangle from the raw layout.
    pub(crate) surface_plan: super::surface_plan::SceneSurfacePlan,
    /// The extent every position in this composition was resolved against.
    ///
    /// Carried so the renderer, the motion sweep and the hit test all measure
    /// the character the same way instead of each recomputing a half-width from
    /// whichever constant was nearest.
    pub(crate) extent: BuddyExtent,
}

impl SceneComposition {
    /// Buddy's drawn position, if the scene has room for it.
    #[allow(dead_code)]
    pub(crate) fn buddy_home(&self) -> Option<(f32, f32)> {
        self.placement.centre()
    }

    /// The extent this frame's placement was resolved against.
    ///
    /// The character is drawn at `placement.scale()`, so the space reserved for
    /// it is the full extent scaled to match - not the full extent. Callers
    /// that test "does this position overlap the content" must use this, or they
    /// assert against a box the character is not actually drawn in.
    pub(crate) fn placed_extent(&self) -> BuddyExtent {
        self.extent.scaled(self.placement.scale())
    }
}

/// Half-width of the widest character the renderer can draw, in logical pixels.
///
/// Delegates to the measured geometry. This used to be `base + SPRITE_MAX_LEAN`,
/// which under-claimed Cat by 15px and every sprite character by 73px
/// vertically: the collision box was a 104x72 rectangle around a character that
/// actually draws 119x145.
/// The leftmost column the actor at `x` may occupy.
///
/// Takes the character's own half-width rather than the widest of the three.
/// The terrain stops at the actor so it does not draw a floor under a figure
/// that is not there, and using the maximum there made the floor stop short of
/// the character in two of three cases.
pub(crate) fn actor_left_edge(half_width: f32, x: f32) -> f32 {
    (x - half_width).max(0.0)
}
/// Measure the regions that Buddy's footprint must respect this frame.
/// Reserve from an already-resolved plan. The public entry point builds one;
/// `compose_scene` reuses its own so the frame has exactly one.
fn reserved_regions_from_plan(
    projection: &Projection,
    layout: &SceneLayout,
    plan: super::surface_plan::SceneSurfacePlan,
) -> Vec<ReservedRegion> {
    let mut regions: Vec<ReservedRegion> = Vec::new();

    // What the frame's surfaces will actually draw, reserved before the
    // character is placed.
    //
    // The scenes used to build their panels inside the stage by hand, so
    // composition - which decides where the character may stand - had no idea
    // the Code source viewport, the verification list, the Read document or
    // the failure text existed. The OI became more informative and the
    // character landed on top of it more often: the better the display got,
    // the more likely the one thing the operator did not need was drawn over
    // the thing they did.
    //
    // The plan is the same value the scenes draw into, so the reservation and
    // the pixels are the same rectangle by construction. Reserving the Code
    // panel *after* the fact would only push the character into the compact
    // scale ladder, because the panel is most of the stage - which is why the
    // character still gets a lane beside short content.
    for (rect, primary) in plan.reserved() {
        regions.push(ReservedRegion {
            rect,
            // The focal artifact is diagnostic: the operator is reading it.
            // Secondary context is ambient, and the character may stand in it
            // when it has to - which is what keeps a list of file names from
            // permanently exiling the character to a corner.
            priority: if primary {
                ContentPriority::Diagnostic
            } else {
                ContentPriority::Ambient
            },
        });
    }

    // The telemetry column is real content - the operator reads the operation,
    // target and workspace from it. It is reserved as *diagnostic*, never as
    // ambient: with a fourteen-node graph every world slot collides, and
    // classifying the readout as disposable let the search trade it away and
    // render the character on top of the text it was obscuring.
    regions.push(ReservedRegion {
        rect: layout.telemetry,
        priority: ContentPriority::Diagnostic,
    });

    // The attention rail holds real controls. It is reserved on every pass at
    // every tier and is never displaced.
    if let Some(rail) =
        super::layout::scene_safe_area(projection.attention_items.len()).attention_rail
    {
        regions.push(ReservedRegion {
            rect: rail,
            priority: ContentPriority::Actionable,
        });
    }

    // Runtime topology is not drawn in the default view (audit item 14), so
    // it no longer reserves regions either. Invisible/nonessential topology
    // must not push Buddy somewhere else.

    regions
}

/// Occupancy of the frame in [0, 1]; dense scenes get quieter motion.
///
/// Measured as a union rather than a sum. Summing rectangle areas double-counts
/// overlaps - and these regions overlap heavily, because the telemetry column
/// and the runtime graph share the stage - so the old sum saturated at 1.0 for
/// almost every frame, and the density it fed was a constant rather than a
/// measurement. The scene consequently never got quieter when it got denser.
pub(crate) fn scene_density(regions: &[ReservedRegion], layout: &SceneLayout) -> f32 {
    let scene_area = SCENE_WIDTH * SCENE_HEIGHT;
    if scene_area <= 0.0 {
        return 0.0;
    }
    let occupied = occupied_area(regions);
    let stage = layout.stage.width * layout.stage.height;
    ((occupied + stage * 0.35) / scene_area).clamp(0.0, 1.0)
}

/// The union area of a set of rectangles, in logical pixels.
///
/// A bounded occupancy map rather than a pairwise union: the scene is 384x256,
/// so a coarse grid resolves the regions the reservation list is made of (the
/// readout column, a handful of runtime nodes, one rail) without a
/// sweep-line construction. Counting each cell once is what makes overlapping
/// reservations cost what they actually cost.
fn occupied_area(regions: &[ReservedRegion]) -> f32 {
    /// Cell size of the occupancy grid, in logical pixels.
    ///
    /// Fine enough that a runtime node and a section of the readout are
    /// distinguished, coarse enough that the whole frame is a few thousand
    /// cells.
    const CELL: f32 = 4.0;
    let columns = (SCENE_WIDTH / CELL).ceil() as usize;
    let rows = (SCENE_HEIGHT / CELL).ceil() as usize;
    if columns == 0 || rows == 0 {
        return 0.0;
    }
    let mut occupied = vec![false; columns * rows];
    for region in regions {
        let width = region.rect.width.max(0.0);
        let height = region.rect.height.max(0.0);
        if width <= 0.0 || height <= 0.0 {
            continue;
        }
        let c0 = (region.rect.x / CELL).floor().max(0.0) as usize;
        let c1 = (((region.rect.x + width) / CELL).ceil() as usize).min(columns);
        let r0 = (region.rect.y / CELL).floor().max(0.0) as usize;
        let r1 = (((region.rect.y + height) / CELL).ceil() as usize).min(rows);
        for row in r0..r1 {
            for column in c0..c1 {
                occupied[row * columns + column] = true;
            }
        }
    }
    occupied.iter().filter(|cell| **cell).count() as f32 * CELL * CELL
}

/// Compose one frame.
pub(crate) fn compose_scene(
    projection: &Projection,
    layout: &SceneLayout,
    _right: f32,
) -> SceneComposition {
    let safe_area = super::layout::scene_safe_area(projection.attention_items.len());
    let plan = super::surface_plan::surface_plan(projection, layout, safe_area);
    let regions = reserved_regions_from_plan(projection, layout, plan);
    let density = scene_density(&regions, layout);
    // The character this frame is placing.
    //
    // Reserving the maximum across Owl, Cat and Bot was safe and permanently
    // pessimistic: the operator picks one mascot, and the reservation covered
    // the widest of the three forever. The framebuffer draws only the selected
    // one, so the reservation was a superset that shrank the available space on
    // every frame - which is what pushed the character down the scale ladder
    // even in scenes that had room.
    //
    // A mascot switch is a frame boundary like any other: the next composition
    // resolves against the new character's extent and finds a legal slot for
    // it, so the old character's box was never needed as a hedge.
    let character = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.character.as_str())
        .filter(|value| !value.is_empty())
        .unwrap_or("owl");
    let extent = super::geometry::extent_for_character(character);
    // The character's presentation mode (audit item 23-25), derived from the
    // mode the projection reports. The placement honours the presence's
    // preferred scale range rather than offering the full shrink ladder to
    // every scene.
    let mode = crate::VisualMode::from_projection(projection);
    let presence = BuddyPresence::for_mode(mode.as_str());
    // The plan is resolved once above and reused here. A second plan would be
    // a second chance for the lane and the reservations to disagree.
    // Resolve the placement before the regions are moved into the result.
    let (min_scale, _) = presence.scale_range();
    let placement = if presence == BuddyPresence::Hidden {
        BuddyPlacement::NoRoom
    } else {
        buddy_placement(layout, &regions, &plan.buddy_lane, &extent, min_scale)
    };
    if std::env::var("ATHENA_DIAG_PLACEMENT").is_ok() {
        eprintln!(
            "placement: {:?} regions={:?} lane={:?} telemetry={:?} stage={:?} anchor={:?}",
            placement,
            regions,
            plan.buddy_lane,
            layout.telemetry,
            layout.stage,
            projection.buddy.as_ref().map(|b| b.anchor.as_str()),
        );
    }
    SceneComposition {
        regions,
        placement,
        presence,
        density,
        extent,
        surface_plan: plan,
    }
}

#[cfg(test)]
mod presence_tests {
    use super::BuddyPresence;

    /// The presence table (audit items 23-25).
    #[test]
    fn presence_matches_the_audit_table() {
        assert_eq!(BuddyPresence::for_mode("idle"), BuddyPresence::Hero);
        assert_eq!(BuddyPresence::for_mode("think"), BuddyPresence::Hero);
        assert_eq!(BuddyPresence::for_mode("search"), BuddyPresence::Companion);
        assert_eq!(BuddyPresence::for_mode("code"), BuddyPresence::Companion);
        assert_eq!(BuddyPresence::for_mode("execute"), BuddyPresence::Companion);
        assert_eq!(
            BuddyPresence::for_mode("approval"),
            BuddyPresence::Peripheral
        );
        assert_eq!(BuddyPresence::for_mode("failure"), BuddyPresence::Companion);
    }

    /// A Hero is never compact; a Peripheral yields without becoming a blob.
    #[test]
    fn presence_scale_ranges_are_ordered() {
        let (hero_min, hero_max) = BuddyPresence::Hero.scale_range();
        assert_eq!(hero_min, 1.0, "a Hero is never compact");
        assert_eq!(hero_max, 1.0);

        let (companion_min, companion_max) = BuddyPresence::Companion.scale_range();
        assert!(companion_min > BuddyPresence::Peripheral.scale_range().0);
        assert!(companion_max > companion_min);

        let (peripheral_min, peripheral_max) = BuddyPresence::Peripheral.scale_range();
        assert!(peripheral_min > 0.0, "a Peripheral is not a blob");
        assert!(peripheral_max < hero_max);
    }
}
