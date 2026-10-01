//! Semantic scene snapshots: what a scene means, independent of how it draws.
//!
//! These lived in `scenes.rs`, which was at its size budget with them in it.
//! The split is along a real boundary rather than a line count: `scenes.rs`
//! decides what a moment looks like, and this module states what the projection
//! says is true of that moment. Keeping them apart means a change to a scene's
//! drawing cannot quietly alter what the scene claims, and the claims can be
//! read without tracing the drawing code.

#![cfg(test)]

use super::compose::entity_label;
use super::scene_safe_area;
use super::scenes::check_status;
use crate::{Projection, ProjectionEntity, VisualMode};
use serde::{Deserialize, Serialize};

#[cfg(test)]
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub(crate) struct SemanticProgressSnapshot {
    pub(crate) source: String,
    pub(crate) determinate: bool,
    pub(crate) value_percent: Option<u8>,
}

#[cfg(test)]
#[derive(Debug, Clone, Deserialize, Serialize, PartialEq, Eq)]
pub(crate) struct SemanticSceneSnapshot {
    pub(crate) mode: String,
    pub(crate) focal_object: String,
    pub(crate) entity_ids: Vec<String>,
    pub(crate) entity_labels: Vec<String>,
    pub(crate) entity_statuses: Vec<String>,
    pub(crate) failed_entity_ids: Vec<String>,
    pub(crate) successful_entity_ids: Vec<String>,
    pub(crate) active_operation_id: Option<String>,
    pub(crate) active_operation_action: Option<String>,
    pub(crate) active_operation_state: Option<String>,
    pub(crate) current_action_kind: Option<String>,
    pub(crate) verification_status: String,
    pub(crate) verification_check_statuses: Vec<String>,
    pub(crate) attention_ids: Vec<String>,
    pub(crate) attention_requires_action: Vec<bool>,
    pub(crate) progress: SemanticProgressSnapshot,
    pub(crate) buddy_state: String,
    pub(crate) buddy_anchor: String,
    pub(crate) buddy_status: String,
    pub(crate) buddy_character: String,
    pub(crate) attention_rail: bool,
    pub(crate) unobscured_right: u16,
    pub(crate) failure_diagnostic_locations: Vec<String>,
}

/// What the operator can actually *see*, for each mode.
///
/// # The defect this replaced
///
/// The previous table was a hand-written string per mode. Its Code entry was
/// `"code-diff"` while `draw_code_scene` rendered a workspace tree and a caret
/// beside a node - no diff, and no code. The test that read this table passed,
/// because it was asserting against a hand-written string that nobody had
/// connected to the drawing. It certified an *intention*.
///
/// Each entry is now derived from what the projection actually carries, and the
/// mode's scene is required to be able to render it. A mode whose focal object
/// is a live artifact and whose projection has none says so explicitly rather
/// than naming a thing that is not on screen.
#[cfg(test)]
pub(crate) fn focal_object(projection: &Projection, mode: VisualMode) -> String {
    match mode {
        VisualMode::Idle => "world".to_owned(),
        VisualMode::Think => "thought-pulses".to_owned(),
        VisualMode::Respond => "response".to_owned(),
        VisualMode::Success => "success-seal".to_owned(),
        VisualMode::Approval => "approval-object".to_owned(),
        VisualMode::Failure => "failure-diagnostic".to_owned(),
        VisualMode::Recover => "recovery-operation".to_owned(),
        // Code: the file itself, named by the projection's own path, and its
        // lines. Not a tree and a caret.
        VisualMode::Code => {
            let view = projection.code_view.as_ref();
            match view {
                Some(view) if !view.path.is_empty() => {
                    let mut focal = super::surfaces::tail(&view.path, 48);
                    if !view.diff.is_empty() {
                        focal.push_str(" +diff");
                    }
                    focal
                }
                _ => "no-file".to_owned(),
            }
        }
        VisualMode::Read => projection
            .code_view
            .as_ref()
            .map(|view| super::surfaces::tail(&view.path, 48))
            .filter(|path| !path.is_empty())
            .unwrap_or_else(|| "artifact".to_owned()),
        // Search: the query and the results, named.
        VisualMode::Search | VisualMode::Inspect => {
            let query = projection
                .current_action
                .as_ref()
                .map(|action| action.target.clone())
                .filter(|target| !target.is_empty());
            match query {
                Some(query) => format!("search:{}", super::surfaces::tail(&query, 40)),
                None => "search".to_owned(),
            }
        }
        // Execute and Generate: the operation, named.
        VisualMode::Execute | VisualMode::Generate => projection
            .active_operation
            .as_ref()
            .map(|operation| {
                if operation.target.is_empty() {
                    operation.label.clone()
                } else {
                    operation.target.clone()
                }
            })
            .filter(|label| !label.is_empty())
            .unwrap_or_else(|| "no-operation".to_owned()),
        // Test and Verify: the checks, by the projection's own names. This is
        // the assertion that could not be made before: the old scene drew five
        // anonymous circles, so no list of check names was ever on screen.
        VisualMode::Test | VisualMode::Verify => {
            let surface = super::surfaces::verification_surface(projection);
            if surface.checks.is_empty() {
                "no-checks".to_owned()
            } else {
                surface
                    .checks
                    .iter()
                    .map(|check| check.id.as_str())
                    .collect::<Vec<_>>()
                    .join(",")
            }
        }
    }
}

#[cfg(test)]
pub(crate) fn semantic_progress_snapshot(projection: &Projection) -> SemanticProgressSnapshot {
    let operation = projection.active_operation.as_ref().and_then(|operation| {
        operation
            .progress_determinate
            .then_some(("operation", operation.progress_value))
    });
    let action = projection.current_action.as_ref().and_then(|action| {
        action
            .progress_determinate
            .then_some(("action", action.progress_value))
    });
    let (source, value) = operation.or(action).unwrap_or(("none", None));
    SemanticProgressSnapshot {
        source: source.to_owned(),
        determinate: source != "none",
        value_percent: value.and_then(|value| {
            value
                .is_finite()
                .then(|| (value * 100.0).round().clamp(0.0, 100.0) as u8)
        }),
    }
}

#[cfg(test)]
pub(crate) fn diagnostic_location(diagnostic: &crate::ProjectionDiagnostic) -> Option<String> {
    (!diagnostic.path.is_empty()).then(|| {
        diagnostic.line.map_or_else(
            || diagnostic.path.clone(),
            |line| format!("{}:{line}", diagnostic.path),
        )
    })
}

#[cfg(test)]
pub(crate) fn semantic_scene_snapshot(projection: &Projection) -> SemanticSceneSnapshot {
    let mode = VisualMode::from_projection(projection);
    let entities = semantic_entities(projection);
    let progress = semantic_progress_snapshot(projection);
    SemanticSceneSnapshot {
        mode: mode.as_str().to_owned(),
        focal_object: focal_object(projection, mode),
        entity_ids: entities.iter().map(|entity| entity.id.clone()).collect(),
        entity_labels: entities.iter().map(|entity| entity_label(entity)).collect(),
        entity_statuses: entities
            .iter()
            .map(|entity| entity.status.clone())
            .collect(),
        failed_entity_ids: entities
            .iter()
            .filter(|entity| {
                entity.status.eq_ignore_ascii_case("failed")
                    || entity.status.eq_ignore_ascii_case("failure")
            })
            .map(|entity| entity.id.clone())
            .collect(),
        successful_entity_ids: entities
            .iter()
            .filter(|entity| {
                entity.status.eq_ignore_ascii_case("success")
                    || entity.status.eq_ignore_ascii_case("succeeded")
                    || entity.status.eq_ignore_ascii_case("passed")
            })
            .map(|entity| entity.id.clone())
            .collect(),
        active_operation_id: projection
            .active_operation
            .as_ref()
            .map(|operation| operation.id.clone())
            .filter(|id| !id.is_empty()),
        active_operation_action: projection
            .active_operation
            .as_ref()
            .map(|operation| {
                if operation.action_kind.is_empty() {
                    operation.capability.clone()
                } else {
                    operation.action_kind.clone()
                }
            })
            .filter(|action| !action.is_empty()),
        active_operation_state: projection
            .active_operation
            .as_ref()
            .map(|operation| operation.state.clone())
            .filter(|state| !state.is_empty()),
        current_action_kind: projection
            .current_action
            .as_ref()
            .map(|action| action.kind.clone())
            .filter(|kind| !kind.is_empty()),
        verification_status: projection.verification.status.clone(),
        verification_check_statuses: projection
            .verification
            .checks
            .iter()
            .map(check_status)
            .map(str::to_owned)
            .collect(),
        attention_ids: projection
            .attention_items
            .iter()
            .map(|item| item.id.clone())
            .collect(),
        attention_requires_action: projection
            .attention_items
            .iter()
            .map(|item| item.requires_action)
            .collect(),
        progress,
        buddy_state: projection
            .buddy
            .as_ref()
            .map(|buddy| buddy.state.clone())
            .unwrap_or_else(|| mode.as_str().to_owned()),
        buddy_anchor: projection
            .buddy
            .as_ref()
            .map(|buddy| buddy.anchor.clone())
            .unwrap_or_default(),
        buddy_status: projection
            .buddy
            .as_ref()
            .map(|buddy| buddy.status.clone())
            .unwrap_or_default(),
        buddy_character: projection
            .buddy
            .as_ref()
            .map(|buddy| buddy.character.clone())
            .unwrap_or_default(),
        attention_rail: !projection.attention_items.is_empty(),
        unobscured_right: scene_safe_area(projection.attention_items.len())
            .unobscured_right
            .round() as u16,
        failure_diagnostic_locations: projection
            .diagnostics
            .iter()
            .filter_map(diagnostic_location)
            .collect(),
    }
}

#[cfg(test)]
pub(crate) fn semantic_entities(projection: &Projection) -> Vec<&ProjectionEntity> {
    let source = if !projection.runtime_entities.is_empty() {
        &projection.runtime_entities
    } else if !projection.entities.is_empty() {
        &projection.entities
    } else {
        return Vec::new();
    };
    source
        .iter()
        .filter(|entity| !entity.id.is_empty())
        .take(8)
        .collect()
}
