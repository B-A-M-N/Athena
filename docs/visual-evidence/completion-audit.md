# Completion audit against the review

Every requirement the review names, and the evidence for it. Checked against the
current tree, not against what I believe I did.

## Code requirements — all evidenced

| requirement | evidence |
|---|---|
| Buddy's rendered extent measured, not assumed | `oi/geometry.rs`: `max_character_extent` walks the transformed lit cells of every pose and frame |
| Actionable/Diagnostic non-negotiable, Ambient only tradeable | `oi/composition.rs`: `is_displaceable()`; ordinal comparison removed |
| Placement returns a result, never an unchecked coordinate | `oi/composition.rs`: `BuddyPlacement::{Full, Compact, NoRoom}` |
| Composition and clamp agree on the safe area | `oi/layout.rs`: `SceneLayout.safe_right`, used by both |
| Telemetry selection by rank, budget from the rect | `oi/telemetry.rs`: `select_lines`, `telemetry_budget` |
| Attention enabled-state shared by hit map and drawing | `oi/attention.rs`: `controls_enabled`, consulted by both |
| Rail header band measured, not stacked into the card | `oi/attention.rs`: `HEADER_BASELINE` |
| Owl activity and status separated | `owl_field.rs`: `owl_posture`, `owl_treatment` |
| Transcript copy preserves the original source | `transcript_selection.rs`: `wrap_preserving_source` |
| Transcript scrollback clamps to real overflow | `transcript_scrollback.rs`: `visible_rows` |
| Reading scene draws the file it is given | `oi/composition.rs`: `real_lines` |
| Reasoning highlight not fabricated | `oi/composition.rs`: `active_index = focused` |
| Search sweep crosses real nodes | `oi/scenes.rs`: `Some(leftmost)` |
| Code caret beside the named file | `oi/scenes.rs`: `active_id.and_then(...)` |
| Execute halo on the active object | `oi/scenes.rs`: resolves via `active_operation` |
| Graph edges use the typed parent_id | `oi/composition.rs`: `parent_id.as_deref()` |
| Workspace tree keeps source order | `oi/layout.rs`: `enumerate().rev()` so a LIFO pop yields source order |
| Density measured as a union, not a sum | `oi/composition.rs`: `occupied_area` |
| Terrain attenuates by measured occupancy | `oi/compose.rs`: `terrain_attenuation` |
| Contact shadow owns its blend state | `render/material.rs`: enables, configures, restores |
| Golden bindings hash pixel-affecting assets | `scripts/cabinet-golden-binding`: `embedded_assets()` |

## Gates present and passing

- `scripts/check-native-buddy-trajectory` — seven transition cases
- `scripts/check-native-buddy-temporal-states` — diagnostics, reduced motion,
  no animations, long transcript
- `scripts/check-native-buddy-resize` — five sizes, mid-transition and settled

## What is NOT done, and cannot be by me

**`native/assets/athenabox/cabinet-golden.json` does not exist.** The cabinet
baseline is unbound. Writing an "approved" manifest requires a human looking at
captures against AthenaBOX(7) and DAGOAL v8; a manifest that says `approved`
because the renderer agreed with itself is the exact failure the review warns
about.

**The OI manifest is stale** - its `renderer_revision` predates this work. The
gate correctly refuses it. Refreshing it is a review action, not a build
action; the regenerated captures are in this directory as evidence.

**Motion quality is unjudged.** All three temporal gates prove *where* the
character was on every presented frame. None of them says whether the movement
reads well. That is a judgement from watching the frames, which is what the
review asks for and what I cannot substitute for.

## The one open design question

Whether Athena should visibly shrink to 0.54 in crowded approval scenes. It is
geometrically necessary - a full-size character cannot fit beside a 206px rail -
and the measured evidence shows the open floor is brighter than the approved
baseline, so nothing is over-attenuated. But whether a character should yield by
becoming smaller is a call against the references, not a bug.
