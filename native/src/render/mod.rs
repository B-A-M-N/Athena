pub(crate) mod buddy;
pub(crate) mod chassis;
pub(crate) mod chassis_panels;
mod color_cache;
pub(crate) mod enclosure;
pub(crate) mod fit;
pub(crate) mod fonts;
pub(crate) mod frame;
pub(crate) mod glyphs;
pub(crate) mod material;
#[path = "oi/mod.rs"]
pub(crate) mod oi;
pub(crate) mod owl_anatomy;
pub(crate) mod owl_field;
#[cfg(test)]
mod owl_parity_tests;
pub(crate) mod owl_lod;
pub(crate) mod presentation;
pub(crate) mod primitives;
pub(crate) mod prompt;
pub(crate) mod terminal;
pub(crate) mod text;
mod text_cache;
pub(crate) mod theme;
pub(crate) mod timeline;
pub(crate) mod transcript;
#[path = "transcript_scrollback.rs"]
pub(crate) mod transcript_scrollback;
#[path = "transcript_selection.rs"]
pub(crate) mod transcript_selection;
