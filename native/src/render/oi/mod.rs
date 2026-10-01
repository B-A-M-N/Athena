//! OI scene boundary and focused rendering components.

pub(crate) const SCENE_WIDTH: f32 = 384.0;
pub(crate) const SCENE_HEIGHT: f32 = 256.0;

/// Overscan margin, in logical pixels, rendered around the visible scene.
///
/// A convex tube pulls its raster outward at the edges: the correct inverse of
/// the bow asks the sampler for coordinates *outside* the visible raster at
/// every border, and that overscan is what makes the image fill the glass
/// instead of sitting inside it as a smaller rectangle. Sizing the scene
/// buffer to exactly the visible area left nothing to sample there, so the
/// barrel either clamped (a flat smear along each edge, with stair-stepped
/// corners) or cropped. The scene is therefore rendered into a larger buffer
/// and the visible window is placed at its centre.
///
/// This is geometry, not content: it changes how much of the frame the tube
/// shows, not what the scene says.
pub(crate) const OVERSCAN: f32 = 16.0;

/// Full size of the rendered scene buffer, including overscan.
pub(crate) const RENDER_WIDTH: f32 = SCENE_WIDTH + OVERSCAN * 2.0;
pub(crate) const RENDER_HEIGHT: f32 = SCENE_HEIGHT + OVERSCAN * 2.0;

/// The OI renders at this multiple of the logical scene density. Everything
/// composes into one high-resolution framebuffer: phosphor dots, glyphs and
/// panel strokes all land on real pixels, and presentation samples that
/// texture directly rather than downsampling any layer first.
pub(crate) const INFO_DENSITY_RATIO: f32 = 4.0;

pub(crate) mod attention;
#[path = "buddy_choreography.rs"]
pub(crate) mod buddy_choreography;
#[path = "choreography.rs"]
pub(crate) mod choreography;
#[path = "placement.rs"]
pub(crate) mod placement;
pub(crate) mod presentation_telemetry;

#[path = "compose.rs"]
mod compose;
#[path = "composition.rs"]
pub(crate) mod composition;
#[path = "geometry.rs"]
pub(crate) mod geometry;
pub(crate) mod glyph_atlas;
#[path = "layout.rs"]
pub(crate) mod layout;
pub(crate) use compose::OiSceneContext;
pub(crate) mod crt_terrain;
#[path = "motion.rs"]
pub(crate) mod motion;
#[path = "scene_artifacts.rs"]
pub(crate) mod scene_artifacts;
#[path = "scene_results.rs"]
pub(crate) mod scene_results;
#[path = "scenes.rs"]
pub(crate) mod scenes;
#[cfg(test)]
#[path = "scenes_fidelity_tests.rs"]
mod scenes_fidelity_tests;
#[path = "scenes_semantic.rs"]
mod scenes_semantic;
#[path = "surface_plan.rs"]
pub(crate) mod surface_plan;
#[path = "surfaces.rs"]
pub(crate) mod surfaces;
#[path = "target.rs"]
pub(crate) mod target;
#[path = "telemetry.rs"]
pub(crate) mod telemetry;
pub(crate) mod text_raster;
pub(crate) use attention::{AttentionAction, attention_hit_map};
pub(crate) use compose::{
    BuddyPresentation, draw_oi_scene, presented_buddy, presented_pose, presented_scale,
    rail_was_drawn,
};
pub(crate) use layout::{
    ATTENTION_PAGE_SIZE, SceneLayout, SceneSafeArea, attention_page_contains, attention_page_count,
    attention_page_range, cycle_attention_page, scene_safe_area,
};
#[cfg(test)]
pub(crate) use motion::buddy_anchor_is_clear;
pub(crate) use motion::buddy_target;
pub(crate) use motion::{BuddyMotion, motion_position};
pub(crate) use target::{OiTarget, dump_framebuffer};
