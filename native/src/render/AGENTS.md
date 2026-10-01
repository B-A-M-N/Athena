# Native Rendering

## Purpose

Rendering turns the authoritative projection into readable terminal or pixel
presentation.

## Ownership

Render modules own layout, animation, scene composition, text, and hit-test
geometry. They do not own task, model, capability, verification, or failure
semantics.

## The design rule

> **The OI emulates historical display technology, not historical information
> architecture.** Rendering may be phosphor, dot-matrix, low-resolution and
> CRT-like; the information surface must remain contemporary, semantic, live,
> and operationally useful. Every prominent non-ambient visual element must
> correspond to projection truth visible to the operator.

Two consequences that are enforced rather than merely stated:

- **Ambient decoration may be unlabeled; operational geometry may not.** A
  node that represents an entity carries a compact label or a derived readout
  from the projection. An object that cannot answer "what real thing in the
  current execution does this represent?" is not drawn. `oi/surfaces.rs`
  derives those labels; `scenes_fidelity_tests.rs` and
  `scripts/check-native-oi-semantics` assert that the projection's own
  distinctive strings reach the screen.
- **Background graphics have no right to exist merely because the reference had
  them.** The reference is the authority on the *material* language and on the
  character's aesthetic, not an obligation to reproduce scenery behind every
  task. The world plane is drawn only where it is the content (idle), as
  texture (thinking), or not at all. Information-dense modes *suppress* it
  rather than dimming it: a dimmed grid is still a grid.

## Local Contracts

- Consume projection truth; do not reclassify backend events into new semantic truth.
- Presentation changes must preserve readable status and diagnostic information.
- Buddy is the least consequential thing on screen. `oi/composition.rs` owns
  which regions are reserved and where its home is; Buddy may relocate, quiet,
  shrink, or yield, but it must never be drawn over actionable or diagnostic
  content. When the scene has no legal position at any size, the composition
  reports that rather than returning an unchecked coordinate, and the scene
  adapts - the content is what survives.
- `oi/geometry.rs` owns the character's measured rendered extent. Composition,
  the framebuffer clamp, the route sweep and the hit-region exclusion all read
  it; none of them recompute a half-width from a nearby constant.
- Reserve regions from content that actually exists. Unconditional bands leave
  the actor with nowhere legal and cause the overlap they were meant to prevent.
- Split large render modules by target, layout, scene, telemetry, attention, and semantic snapshot concerns.

## Work Guidance

Keep platform FFI out of renderers and avoid string-matching backend statuses
when the bridge can carry typed failure data.

## Verification

Run native tests and semantic/visual golden checks where applicable.

Clippy runs with `-D warnings` in this repository's `native-clippy` target, so
an unused import, an unused binding, a redundant cast or a redundant match is a
build failure, not a suggestion. It caught more than style: a `schematic` flag
computed and never used, which meant the reading scene's fallback was still
drawing ragged prose-like lines when the projection had given it no file at all -
the exact behaviour the review asks to be unmistakably abstract. Dead code in a
renderer is a second, unexercised description of how something draws.

The character's trajectory is gated, not assumed. Two scripts drive the real
binary through transitions and read what the renderer recorded - the position,
the scale it placed the character at, and whether a card was actually on
screen:

- `scripts/check-native-buddy-trajectory` - the transition cases: sparse to
  crowded, into and out of approval, approval with failure, anchor changes,
  mascot changes, and the largest character entering approval.
- `scripts/check-native-buddy-temporal-states` - changing diagnostics,
  reduced motion, no animations, and a long-running transcript.
- `scripts/check-native-buddy-resize` - the window resized through every size
  the visual gate names, both while a transition is in flight and while the
  character is settled. A resize changes the safe area the composition places
  against, so a character already easing toward a position computed for the old
  width is the case most likely to expose a disagreement between the placement
  and the clamp.

Both read the renderer's own decisions. An earlier version of the trajectory
gate inferred what was on screen from the projection's mode, and produced four
different walls of collisions that did not exist; the rule is that a gate must
never infer the screen from metadata when the renderer can be asked.

## Child DOX Index

| Path | Purpose |
|------|---------|
| `oi/` | Logical OI target, layout, motion, attention, scene, and telemetry boundaries |
| `oi/mod.rs` | Composition-only module boundary and narrow re-exports |
| `oi/composition.rs` | Shared scene composition: measured reserved regions by class, Buddy's placement result, and frame density |
| `oi/geometry.rs` | One measured authority for each character's rendered extent, across every pose and frame |
| `oi/target.rs` | OI framebuffer, texture, and target-owned buddy position integration |
| `oi/layout.rs` | Safe areas, content-adaptive scene layout, workspace-tree layout, and runtime-graph geometry |
| `oi/scenes.rs` | Idle, execute, approval, failure, success, and think scenes; the shared verification status vocabulary |
| `oi/scene_artifacts.rs` | Live code, read, operation, and verification artifact scenes |
| `oi/scene_results.rs` | Search/inspect: typed search results when reported, workspace context otherwise |
| `oi/scenes_semantic.rs` | Semantic snapshot the gates read back |
| `oi/scenes_fidelity_tests.rs` | Visible-content and referent assertions over the real draw path |
| `oi/scenes_graph.rs` | Runtime graph and workspace topology drawers, confined to the planned secondary surface including labels |
| `oi/surfaces.rs` | The live artifact content model: source windows, diffs, named checks, the ambient policy, and what a scene actually put on screen |
| `oi/surface_plan.rs` | One per-frame layout plan consumed by composition and every scene drawer; content-adaptive heights for the Test, Execute, and Failure artifacts |
| `oi/placement.rs` | Buddy placement search against reserved regions |
| `oi/attention.rs` | Attention actions, hit maps, paging, rail, and approval buttons |
| `oi/motion.rs` | Buddy targets from composition, swept-footprint clearance, easing, and packet motion |
| `oi/buddy_choreography.rs` | The character's pose transitions: which pose it is leaving, which it is arriving at, and how far through |
| `oi/choreography.rs` | The frame's shared plan: the event identity, the character's beat, and what the scene and the character react to together |
| `owl_field.rs` | The Owl's procedural dot field, posture, and draw loop |
| `owl_lod.rs` | The Owl's dot-field level of detail in one coordinate system |
| `timeline.rs` (render/) | One presentation clock with a named input per effect: continuous, family, mode, event, entrance, loop |
| `oi/telemetry.rs` | Ranked telemetry plan, rect-derived line budget, and readout drawing |
| `oi/presentation_telemetry.rs` | Per-frame rendered extent, telemetry edge, rail, and rasterised spans published to acceptance gates |
| `oi/compose.rs` | Frame orchestration and scene dispatch |
| `oi/text_raster.rs` | One glyph path and one rendered-span recorder for all scene text |
| `oi/glyph_atlas.rs` | FontCatalog-derived OI glyph atlas: bounded charset, Xft metrics, GPU texture; construction wired in the window runtime |
| `oi/crt_terrain.rs` | Atmospheric CRT treatment and terrain-plane drawing, extracted from compose.rs |
| `fonts.rs` | Xft font-face acquisition, metrics, scale reconfiguration, and teardown; subordinate to text rendering |
| `color_cache.rs` | Bounded Xft color allocation, reuse, and teardown owned by the text surface |
| `text_cache.rs` | Bounded text-width cache lifecycle and scale-reset behavior |
