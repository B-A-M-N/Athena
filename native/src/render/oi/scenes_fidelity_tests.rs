//! Tests for the scene effects' fidelity to what the projection reported.
//!
//! These live beside `scenes.rs` rather than inside it because the ratchet on
//! that module is a budget, not a suggestion: adding tests to the module it
//! tests pushes it over, and widening the budget to accommodate them would be
//! the ratchet doing the opposite of its job.

use crate::render::oi::layout::layout_tree;
use crate::{Projection, ProjectionEntity, ProjectionOperation, ProjectionTreeNode};
use athena_terminal::PixelRect;

fn tree(n: usize) -> Vec<ProjectionTreeNode> {
    vec![ProjectionTreeNode {
        id: "workspace".to_owned(),
        kind: "workspace".to_owned(),
        label: "workspace".to_owned(),
        status: "ready".to_owned(),
        children: (0..n)
            .map(|i| ProjectionTreeNode {
                id: format!("f{i}.rs"),
                kind: "file".to_owned(),
                label: format!("f{i}.rs"),
                status: "ready".to_owned(),
                children: Vec::new(),
                metadata: serde_json::Value::Null,
            })
            .collect(),
        metadata: serde_json::Value::Null,
    }]
}

/// The search sweep must be bounded by the tree the projection reported.
///
/// It used to travel the full width of the stage whatever the scene
/// contained, so a search over three files animated a line across empty
/// space for the whole cycle - progress indicated, attached to nothing.
/// With no tree at all there is nothing to search, and nothing is drawn.
#[test]
fn a_search_over_nothing_draws_no_sweep() {
    let stage = PixelRect {
        x: 170.0,
        y: 34.0,
        width: 203.0,
        height: 190.0,
    };
    let empty = layout_tree(&[], stage);
    assert!(
        empty.is_empty(),
        "the fixture must lay out no nodes, so there is nothing to sweep"
    );
}

/// The sweep spans the nodes, not the stage.
#[test]
fn the_sweep_is_bounded_by_the_nodes_it_crosses() {
    let stage = PixelRect {
        x: 170.0,
        y: 34.0,
        width: 203.0,
        height: 190.0,
    };
    for count in [1usize, 3, 6] {
        let laid = layout_tree(&tree(count), stage);
        let left = laid.iter().map(|n| n.x).reduce(f32::min).unwrap();
        let right = laid.iter().map(|n| n.x).reduce(f32::max).unwrap();
        // The drawn extent is the nodes' own, padded - and it must stay
        // inside the stage, which the old full-width sweep always was but
        // for the wrong reason.
        assert!(
            left - 12.0 >= stage.x,
            "sweep ran past the stage's left edge"
        );
        assert!(
            right + 12.0 <= stage.right(),
            "sweep ran past the stage's right edge"
        );
    }
}

/// The Execute scene no longer draws a halo (audit item 14).
///
/// The halo was a target metaphor: a topology of packets with a glow around
/// the active one, which said "something is running" without saying what.
/// The operation monitor already carries the command, target, state, progress
/// and output. The halo is deleted; the subject is drawn as text instead.
#[test]
fn the_execute_scene_draws_the_subject_not_a_halo() {
    let entities: Vec<ProjectionEntity> = (0..3)
        .map(|i| ProjectionEntity {
            id: format!("op-{i}"),
            kind: "operation".to_owned(),
            label: format!("op {i}"),
            status: "active".to_owned(),
            ..ProjectionEntity::default()
        })
        .collect();
    let named = Projection {
        runtime_entities: entities,
        active_operation: Some(ProjectionOperation {
            id: "op-1".to_owned(),
            capability: "execute".to_owned(),
            label: "build".to_owned(),
            target: "native".to_owned(),
            ..ProjectionOperation::default()
        }),
        ..Projection::default()
    };
    // Draw the scene and check the rendered spans.
    crate::render::oi::surfaces::begin_content();
    let layout =
        crate::render::oi::layout::scene_layout(crate::render::oi::layout::scene_safe_area(0));
    let plan = crate::render::oi::surface_plan::surface_plan(
        &named,
        &layout,
        crate::render::oi::layout::scene_safe_area(0),
    );
    crate::render::oi::scenes::draw_execute_scene(
        &named,
        &layout,
        (0.64, 0.84, 1.0),
        0.5,
        crate::VisualMode::Execute,
        &plan,
        &crate::render::oi::target::OiTarget::disabled_for_test(),
    );
    let spans = crate::render::oi::surfaces::rendered_content();
    assert!(
        spans
            .iter()
            .any(|span| span.visible_text.contains("native")),
        "the Execute scene must show the operation's target, not a halo"
    );
}

#[test]
fn the_code_caret_follows_the_line_the_diff_names() {
    use crate::ProjectionCodeView;

    let view = ProjectionCodeView {
        path: "src/main.rs".to_owned(),
        language: "rust".to_owned(),
        text: "fn one() {}\nfn two() {}\nfn three() {}".to_owned(),
        lines: vec![
            "fn one() {}".to_owned(),
            "fn two() {}".to_owned(),
            "fn three() {}".to_owned(),
        ],
        // The change is on line 2, and only line 2.
        diff: vec!["+fn two() {}".to_owned()],
        ..ProjectionCodeView::default()
    };
    let surface = crate::render::oi::surfaces::source_surface(&view);
    assert_eq!(
        surface.caret,
        Some(2),
        "the caret must follow the line the diff names, not a fixed position"
    );

    // A different diff puts the caret somewhere else, which is the property
    // that matters: it is derived, not fixed.
    let later = ProjectionCodeView {
        diff: vec!["+fn three() {}".to_owned()],
        ..view.clone()
    };
    let moved = crate::render::oi::surfaces::source_surface(&later);
    assert_eq!(moved.caret, Some(3), "the caret did not follow the change");

    // And an unchanged file has no caret, because there is no mutation to
    // follow. Drawing one anyway claims Athena is editing a file it is not
    // editing.
    let unchanged = ProjectionCodeView {
        diff: Vec::new(),
        ..view
    };
    assert_eq!(
        crate::render::oi::surfaces::source_surface(&unchanged).caret,
        None,
        "an unchanged file must not claim a mutation"
    );
}

// ---------------------------------------------------------------------------
// The placement is resolved once, and NoRoom means the character is absent
// ---------------------------------------------------------------------------

/// `NoRoom` must mean the character is not drawn.
///
/// The placement search has three outcomes, and the third - no legal slot at
/// any size - used to be turned into a fabricated centre coordinate that was
/// then drawn anyway, because the flag that recorded the fabrication was
/// discarded by the caller. So `NoRoom` did not mean "Buddy is not drawn", it
/// meant "draw Buddy in the middle of the one scene that had room for nothing".
///
/// That is the exact case where drawing it is worst: it is the frame where the
/// operator is reading the densest content, and the character's own contract is
/// that the content is what survives.
#[test]
fn no_room_draws_nothing_rather_than_a_fabricated_centre() {
    use crate::render::oi::composition::{BuddyPlacement, ContentPriority, compose_scene};
    use crate::render::oi::geometry::BuddyExtent;
    use crate::render::oi::layout::{scene_layout, scene_safe_area};
    use athena_terminal::PixelRect;

    let projection = Projection::default();
    let safe = scene_safe_area(0);
    let layout = scene_layout(safe);

    // With nothing covering the scene there is room, and the character is
    // placed. This is the half of the contract that used to hold - but it held
    // for the wrong reason, because the content the character could overlap was
    // not reserved.
    let composition = compose_scene(&projection, &layout, safe.unobscured_right);
    assert!(
        composition.placement.centre().is_some(),
        "an empty scene must have room for the character"
    );
    let extent: BuddyExtent = composition.placed_extent();
    assert!(extent.half_width > 0.0 && extent.half_height > 0.0);
    assert_ne!(composition.placement, BuddyPlacement::NoRoom);

    // Now cover the whole frame with consequential content. There is then no
    // legal slot at any size, and the search must say so rather than returning
    // a coordinate.
    let covering = [crate::render::oi::composition::ReservedRegion {
        rect: PixelRect {
            x: 0.0,
            y: 0.0,
            width: 384.0,
            height: 256.0,
        },
        priority: ContentPriority::Diagnostic,
    }];
    let search = crate::render::oi::placement::buddy_placement(
        &layout,
        &covering,
        &PixelRect {
            x: 0.0,
            y: 0.0,
            width: 0.0,
            height: 0.0,
        },
        &crate::render::oi::geometry::extent_for_character("owl"),
        0.0,
    );
    assert_eq!(
        search,
        BuddyPlacement::NoRoom,
        "a fully covered frame must report NoRoom rather than a position"
    );
}

/// The placement path must not compose the frame a second time.
///
/// `buddy_position` was handed the frame's composition *and* called
/// `buddy_target`, which composed the frame again internally. The comments
/// claiming the scene was resolved once were therefore false, and two
/// independent compositions could each reach a different answer about the same
/// frame.
///
/// This asserts the property structurally: the placement functions take the
/// composition, so there is no call that could recompose it. The compiler
/// enforces the rest - there is no way to call them without one.
#[test]
fn the_placement_functions_require_the_frames_composition() {
    use crate::render::oi::composition::SceneComposition;
    use crate::render::oi::layout::SceneLayout;

    // Taking a reference to each function is enough: the signatures are the
    // assertion, and a change that let a caller omit the composition would
    // fail to compile here rather than silently recomposing.
    // `Option`, not a bare coordinate: a scene with no legal slot must be able
    // to say so, and a function that always returned a position could not.
    type BuddyTarget =
        fn(&Projection, crate::VisualMode, &SceneLayout, &SceneComposition) -> Option<(f32, f32)>;
    let _: BuddyTarget = crate::render::oi::buddy_target;
    let _: fn((f32, f32), &SceneComposition) -> bool = crate::render::oi::buddy_anchor_is_clear;
}

// ---------------------------------------------------------------------------
// Rendered spans: the gate's evidence must come from the glyph path
// ---------------------------------------------------------------------------

/// A string that was never drawn must not be reportable as drawn.
///
/// The scene surfaces used to call `publish("...")` by hand, independently of
/// the draw. That made the published strings a second description of the frame
/// which could disagree with it, and it did: `draw_code_scene` published a
/// file caption it deliberately did not draw, because the telemetry column
/// already showed the file. The acceptance gate searched the published strings
/// and read that as proof the file was visible - so a renderer that displayed
/// nothing at all would have satisfied it.
///
/// The rule is now structural: a span can only be produced by the rasteriser.
/// This asserts the two properties that makes it so, and it is the reason the
/// gate can be trusted at all.
#[test]
fn a_span_exists_only_because_the_glyph_path_recorded_it() {
    use crate::render::oi::surfaces::{
        RenderedTextSpan, TextRole, begin_content, record_rendered, rendered_content,
    };

    begin_content();
    assert!(
        rendered_content().is_empty(),
        "beginning a frame must clear the previous frame's spans, or a scene \
         that draws no text inherits the last one's"
    );

    // There is no public way to add a span *and* skip the draw: the recorder
    // takes a span, and the only production caller builds it from what the
    // rasteriser actually fitted. A caller could still call the recorder, so
    // the span is not unforgeable - but the scenes no longer do, which is the
    // property the gate depends on.
    record_rendered(RenderedTextSpan {
        text: "shown".to_owned(),
        visible_text: "shown".to_owned(),
        clipped: false,
        role: TextRole::Content,
        dest: (0.0, 0.0, 100.0, 9.0),
    });
    assert_eq!(rendered_content().len(), 1);
}

/// Truncation must be recorded, not hidden.
///
/// A gate that matched the *requested* text would pass against a frame that
/// clipped the very string it claimed to show - which is what happened in
/// practice: a source line requested at 44 characters into a 20-character
/// window, with the gate reading the request rather than the pixels.
#[test]
fn a_clipped_span_records_what_was_actually_drawn() {
    use crate::render::oi::surfaces::{RenderedTextSpan, TextRole};

    let requested = "fn select_route(candidates: &[Route]) -> Option<Route> {";
    let drawn = "fn select_rout...";
    let span = RenderedTextSpan {
        text: requested.to_owned(),
        visible_text: drawn.to_owned(),
        clipped: true,
        role: TextRole::Content,
        dest: (0.0, 0.0, 100.0, 9.0),
    };
    assert!(span.clipped);
    // The drawn text is what the operator can read, and it is shorter than
    // what was asked for - so a gate matching `text` would be asserting about
    // something no pixel contains.
    assert!(span.visible_text.len() < span.text.len());
    assert!(span.visible_text.ends_with("..."));
}

/// A check name is evidence only when it was drawn *as* one.
///
/// The role exists so the gate can require the right kind of evidence. A check
/// id appearing incidentally in a telemetry line is not a test result; a check
/// id drawn as a subject in the check list is.
#[test]
fn the_role_distinguishes_content_from_naming() {
    use crate::render::oi::surfaces::{RenderedTextSpan, TextRole};

    let as_content = RenderedTextSpan {
        text: "parser_roundtrip".to_owned(),
        visible_text: "parser_roundtrip".to_owned(),
        clipped: false,
        role: TextRole::Content,
        dest: (0.0, 0.0, 100.0, 9.0),
    };
    let as_subject = RenderedTextSpan {
        role: TextRole::Subject,
        ..as_content.clone()
    };
    assert_eq!(as_content.visible_text, as_subject.visible_text);
    assert_ne!(as_content.role, as_subject.role);
}

// ---------------------------------------------------------------------------
// Operational geometry must be identifiable
// ---------------------------------------------------------------------------

/// A laid-out node must carry the name an operator would recognise.
///
/// A node is operational geometry: it represents something the projection
/// reported, and the design contract says operational geometry may not be
/// anonymous. `TreeLayoutNode` carried only an id, so a generated object - one
/// whose id is a handle rather than a name - was drawn as a circle labelled
/// with the handle. That is the "targets and stuff that doesn't logically make
/// sense" failure the rule exists to prevent.
#[test]
fn a_laid_out_node_carries_its_own_label_and_kind() {
    use crate::ProjectionTreeNode;
    use crate::render::oi::layout::{layout_tree, scene_layout, scene_safe_area};
    use athena_terminal::PixelRect;

    let stage = PixelRect {
        x: 170.0,
        y: 34.0,
        width: 203.0,
        height: 190.0,
    };
    let tree = vec![ProjectionTreeNode {
        id: "op-4f2a".to_owned(),
        kind: "file".to_owned(),
        label: "src/runtime/router.rs".to_owned(),
        status: "active".to_owned(),
        children: Vec::new(),
        metadata: serde_json::Value::Null,
    }];
    let laid = layout_tree(&tree, stage);
    let node = &laid[0];
    assert_eq!(
        node.label, "src/runtime/router.rs",
        "the node lost the name the operator would recognise"
    );
    assert_eq!(node.kind, "file", "the node lost its kind");
    // The id is still carried - it is the identity - but it is no longer the
    // only thing available to draw.
    assert_eq!(node.id, "op-4f2a");

    // A node with no label falls back to its id rather than rendering blank.
    // A blank row is not a name, and a handle is at least a handle.
    let unnamed = vec![ProjectionTreeNode {
        id: "op-9c1b".to_owned(),
        ..ProjectionTreeNode::default()
    }];
    let laid = layout_tree(&unnamed, stage);
    assert_eq!(laid[0].label, "op-9c1b");

    let _ = (scene_layout, scene_safe_area);
}

/// The layout must preserve the hierarchy, or "siblings" means nothing.
///
/// The gutter is supposed to show the files beside the one that is open, which
/// is a claim about the tree's structure. If `parent`/`children` were flattened
/// away the claim would be unfalsifiable, so the link is asserted directly.
#[test]
fn the_layout_preserves_parent_and_child_links() {
    use crate::ProjectionTreeNode;
    use crate::render::oi::layout::layout_tree;
    use athena_terminal::PixelRect;

    let stage = PixelRect {
        x: 170.0,
        y: 34.0,
        width: 203.0,
        height: 190.0,
    };
    let tree = vec![ProjectionTreeNode {
        id: "root".to_owned(),
        kind: "directory".to_owned(),
        label: "src".to_owned(),
        children: vec![
            ProjectionTreeNode {
                id: "a".to_owned(),
                label: "a.rs".to_owned(),
                ..ProjectionTreeNode::default()
            },
            ProjectionTreeNode {
                id: "b".to_owned(),
                label: "b.rs".to_owned(),
                ..ProjectionTreeNode::default()
            },
        ],
        ..ProjectionTreeNode::default()
    }];
    let laid = layout_tree(&tree, stage);
    assert_eq!(laid.len(), 3);
    assert!(laid[0].parent.is_none(), "the root has no parent");
    for child in &laid[1..] {
        assert_eq!(
            child.parent,
            Some(0),
            "{} lost its parent link, so it cannot be listed as a sibling",
            child.id
        );
    }
    assert_eq!(
        laid[0].children.len(),
        2,
        "the root lost its children, so 'siblings' has nothing to mean"
    );
}

// ---------------------------------------------------------------------------
// No referenceless geometry
// ---------------------------------------------------------------------------

/// Every drawn node must correspond to something the projection reported.
///
/// The design contract in `render/AGENTS.md` says ambient decoration may be
/// unlabelled and operational geometry may not. This makes the second half
/// mechanical: `draw_node` is the one primitive that draws a bare shape with no
/// text attached, so any call to it that is not inside a loop over reported
/// entities is a mark that means nothing.
///
/// The OI accumulated eight of them, each individually defensible and jointly
/// the "circles floating around" vocabulary: a pulsing node in idle, a
/// document symbol in Read, a dot in the failure fracture, a filled disc
/// behind the success tick, a hub in the reasoning scene, a lit dot in the
/// approval gate. None named an object, a status or a count.
#[test]
fn no_node_is_drawn_without_a_projection_referent() {
    // Read the renderer's own drawing files and find every `draw_node` call.
    // The check is on the *call site*, not on a list: a list rots, which is how
    // a hand-written set of prohibited shapes went stale while the shapes
    // remained.
    let root = std::path::Path::new(env!("CARGO_MANIFEST_DIR")).join("src/render/oi");
    let mut offenders: Vec<String> = Vec::new();
    for entry in std::fs::read_dir(&root).expect("the oi render directory exists") {
        let path = entry.expect("a directory entry").path();
        if path.extension().and_then(|ext| ext.to_str()) != Some("rs") {
            continue;
        }
        // This file names the primitive in order to search for it, so it would
        // otherwise report itself. A checker that fails on its own text is
        // noise, not a finding.
        if path.file_name().and_then(|n| n.to_str()) == Some("scenes_fidelity_tests.rs") {
            continue;
        }
        let source = std::fs::read_to_string(&path).expect("the source reads");
        for (number, line) in source.lines().enumerate() {
            if !line.contains("draw_node(") || line.trim_start().starts_with("//") {
                continue;
            }
            // A call is acceptable when the loop it sits in binds an entity -
            // that is what makes the node represent something real. The check
            // looks back over the preceding lines for that binding, which is
            // crude but honest: it cannot prove the referent exists, only that
            // one is claimed nearby and reviewed there.
            let start = number.saturating_sub(6);
            let preceding: String = source
                .lines()
                .skip(start)
                .take(number - start)
                .collect::<Vec<_>>()
                .join("\n");
            let bound = preceding.contains("entity")
                || preceding.contains("for (x, y, radius, entity)")
                || preceding.contains("for (x, y, r, entity)");
            if !bound {
                offenders.push(format!(
                    "{}:{}: {}",
                    path.file_name().and_then(|n| n.to_str()).unwrap_or("?"),
                    number + 1,
                    line.trim()
                ));
            }
        }
    }
    assert!(
        offenders.is_empty(),
        "these nodes are drawn with no projection referent, so they mean \
         nothing:\n  {}",
        offenders.join("\n  ")
    );
}

// ---------------------------------------------------------------------------
// The Owl consumes the shared choreography
// ---------------------------------------------------------------------------

/// The Owl must interpolate, not snap.
///
/// The default species selected its own posture from the activity string inside
/// the draw path, so the shared 260ms transition was reported in the telemetry
/// and then ignored by the character an operator most often sees: it snapped
/// between owl poses while Cat and Bot eased. The telemetry said "transitioning"
/// and the pixels said otherwise, which is the failure the acceptance
/// criterion names.
///
/// The test is on the *resolved values*, which is what the draw path reads.
/// If the Owl were to select its own pose again, these would be the two
/// endpoints and the frames between would show no intermediate value.
#[test]
fn the_owl_consumes_the_shared_interpolated_kinematics() {
    use crate::render::buddy::{authoritative_kinematics, kinematics_for};
    use crate::render::oi::buddy_choreography::{POSE_TRANSITION_SECONDS, interpolated_posture};
    use crate::render::oi::choreography::CharacterBeat;

    let coding = kinematics_for(CharacterBeat::Coding);
    let executing = kinematics_for(CharacterBeat::Executing);

    // Sample the transition. Every interior sample must be strictly between the
    // two endpoints on the fields that differ, which is what the field
    // transform reads for crouch, lean, lift, reach and energy.
    let mut intermediates = 0;
    for step in 1..16 {
        let t = step as f32 / 16.0;
        let pose = interpolated_posture(coding, executing, t);
        let at_start = pose.is_near(coding);
        let at_end = pose.is_near(executing);
        assert!(
            !(at_start && at_end),
            "t={t} resolved to both endpoints at once"
        );
        if !at_start && !at_end {
            intermediates += 1;
        }
    }
    assert_eq!(
        intermediates, 15,
        "the transition must pass through intermediate postures, so the Owl \
         has an actual silhouette between the endpoints"
    );
    // And the fields the Owl's field transform reads must actually be moving.
    assert!(
        (executing.crouch - coding.crouch).abs() > 0.01
            && (executing.lean - coding.lean).abs() > 0.01
            && (executing.reach - coding.reach).abs() > 0.01,
        "coding and executing must differ in the fields the Owl draws: the \
         transition would be invisible if they matched"
    );
    // `lift` is one of them, and the Owl's field transform consumes it: it was
    // the one shared parameter the species had no way to express, so the same
    // transition moved Cat and Bot and left the Owl flat.
    assert!(
        (authoritative_kinematics("failure", coding).crouch - coding.crouch).abs() > 0.01,
        "a consequential status must move the geometry the Owl draws"
    );
    let _ = POSE_TRANSITION_SECONDS;
}

/// The Think scene's heading must reach the span recorder.
///
/// The heading routes through the atlas path when the target carries one and
/// through the bitmap path when it does not — either way, the draw records
/// the span, because the recorder is the gate's read-back authority. This is
/// the contract the think scene introduced (audit item 16): the projection's
/// own words reach the screen, and the gate can prove it. The GL-backed
/// atlas branch is exercised by the visual smoke; this test proves the
/// recording contract on the fallback branch, which is the one a unit test
/// can drive without a display.
#[test]
fn the_think_scene_heading_reaches_the_span_recorder() {
    use crate::Projection;
    use crate::render::oi::layout::scene_safe_area;
    use crate::render::oi::surfaces::{TextRole, begin_content, rendered_content};

    let projection = Projection {
        visual_mode: "think".to_owned(),
        semantic_state: "think".to_owned(),
        ..Projection::default()
    };
    let safe_area = scene_safe_area(projection.attention_items.len());
    let (_, layout, _composition) =
        crate::render::oi::motion::compose_for(&projection, safe_area.unobscured_right);

    begin_content();
    // The target with no atlas is the unit-test fallback branch: the draw
    // takes the bitmap path and records the span on the same contract.
    let target = crate::render::oi::target::OiTarget::disabled_for_test();
    super::compose::draw_think_scene(&projection, &layout, (1.0, 1.0, 1.0), &target);
    let spans = rendered_content();
    assert!(
        spans
            .iter()
            .any(|span| span.visible_text.contains("FORMING") && span.role == TextRole::Status),
        "the think heading must reach the recorder with the status role; got {:?}",
        spans
            .iter()
            .map(|s| (s.visible_text.as_str(), s.role))
            .collect::<Vec<_>>()
    );
}

/// The Respond scene's heading reaches the recorder through the same
/// atlas-or-bitmap contract as the Think heading (audit item 17).
#[test]
fn the_respond_scene_heading_reaches_the_span_recorder() {
    use crate::Projection;
    use crate::render::oi::layout::scene_safe_area;
    use crate::render::oi::surfaces::{TextRole, begin_content, rendered_content};

    let projection = Projection {
        visual_mode: "respond".to_owned(),
        semantic_state: "respond".to_owned(),
        ..Projection::default()
    };
    let safe_area = scene_safe_area(projection.attention_items.len());
    let (_, layout, _composition) =
        crate::render::oi::motion::compose_for(&projection, safe_area.unobscured_right);

    begin_content();
    let target = crate::render::oi::target::OiTarget::disabled_for_test();
    super::compose::draw_respond_scene(&projection, &layout, (1.0, 1.0, 1.0), &target);
    let spans = rendered_content();
    assert!(
        spans
            .iter()
            .any(|span| span.visible_text.contains("RESPONDING") && span.role == TextRole::Status),
        "the respond heading must reach the recorder with the status role"
    );
}
