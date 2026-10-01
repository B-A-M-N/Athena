//! Projection bridge DTO schema.
//!
//! These types define the stable wire contract between Python and the native
//! binary. Keep this module versioned; do not import Python business rules.
//!
use std::collections::VecDeque;
use std::time::Instant;

use serde::Deserialize;

#[cfg(unix)]
mod animation;
#[cfg(unix)]
pub(crate) use animation::{AnimationState, frame_animation_key};

pub(crate) const NATIVE_BRIDGE_SCHEMA_VERSION: u32 = 6;
pub(crate) const PREVIOUS_NATIVE_BRIDGE_SCHEMA_VERSION: u32 = 5;
pub(crate) const LEGACY_NATIVE_BRIDGE_SCHEMA_VERSION: u32 = 2;

pub(crate) fn default_bridge_schema_version() -> u32 {
    LEGACY_NATIVE_BRIDGE_SCHEMA_VERSION
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionFrame {
    #[serde(default = "default_bridge_schema_version")]
    pub(crate) schema_version: u32,
    pub(crate) title: Option<String>,
    pub(crate) status: Option<String>,
    #[serde(default)]
    pub(crate) conversation: Vec<ProjectionMessage>,
    #[serde(default)]
    pub(crate) self_host_phase: Option<String>,
    #[serde(default)]
    pub(crate) visual_mode: Option<String>,
    pub(crate) semantic_state: Option<String>,
    #[serde(default)]
    pub(crate) oi: Vec<String>,
    #[serde(default)]
    pub(crate) instruments: Vec<serde_json::Value>,
    #[serde(default)]
    pub(crate) system_status: Option<String>,
    #[serde(default)]
    pub(crate) network_status: Option<String>,
    #[serde(default)]
    pub(crate) activity_status: Option<String>,
    #[serde(default)]
    pub(crate) entities: Option<Vec<ProjectionEntity>>,
    #[serde(default)]
    pub(crate) workspace_entities: Option<Vec<ProjectionEntity>>,
    #[serde(default)]
    pub(crate) runtime_entities: Option<Vec<ProjectionEntity>>,
    #[serde(default)]
    pub(crate) alerts: Option<Vec<String>>,
    #[serde(default)]
    pub(crate) attention_items: Option<Vec<ProjectionAttention>>,
    #[serde(default)]
    pub(crate) active_operation: Option<ProjectionOperation>,
    #[serde(default)]
    pub(crate) current_action: Option<ProjectionAction>,
    #[serde(default)]
    pub(crate) code_view: Option<ProjectionCodeView>,
    #[serde(default)]
    pub(crate) diagnostics: Option<Vec<ProjectionDiagnostic>>,
    #[serde(default)]
    pub(crate) verification: Option<ProjectionVerification>,
    #[serde(default)]
    pub(crate) progress: Option<serde_json::Value>,
    #[serde(default)]
    pub(crate) buddy: Option<ProjectionBuddy>,
    #[serde(default)]
    pub(crate) model_request: Option<ProjectionModelRequest>,
    #[serde(default)]
    pub(crate) workspace_tree: Option<Vec<ProjectionTreeNode>>,
    #[serde(default)]
    pub(crate) search_results: Option<ProjectionSearchResults>,
    #[serde(default)]
    pub(crate) runtime_tree: Option<Vec<ProjectionTreeNode>>,
    #[serde(default)]
    pub(crate) trace: Option<Vec<String>>,
    #[serde(default)]
    pub(crate) stream_tail: Option<Vec<String>>,
    #[serde(default)]
    pub(crate) failure: Option<ProjectionFailure>,
    #[serde(default)]
    pub(crate) layout: Option<serde_json::Value>,
    #[serde(default)]
    pub(crate) view: Option<ProjectionView>,
    #[serde(default)]
    pub(crate) navigation: Option<ProjectionNavigation>,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionMessage {
    // Bridge-compatibility identity; presentation order is authoritative and
    // identity is unused. Defaults stop one missing `id` from blanking the
    // whole transcript rather than dropping one message.
    #[allow(dead_code)]
    #[serde(default)]
    pub(crate) id: u64,
    #[serde(default)]
    pub(crate) role: String,
    #[serde(default)]
    pub(crate) text: String,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionNavigation {
    #[serde(default)]
    pub(crate) pane: String,
    #[serde(default)]
    pub(crate) direction: String,
    #[serde(default)]
    pub(crate) amount: i32,
}

#[derive(Debug, Default, Deserialize, Clone)]
#[allow(dead_code)]
pub(crate) struct ProjectionAction {
    #[serde(default)]
    pub(crate) kind: String,
    #[serde(default)]
    pub(crate) label: String,
    #[serde(default)]
    pub(crate) target: String,
    #[serde(default)]
    pub(crate) detail: String,
    #[serde(default)]
    pub(crate) query: String,
    #[serde(default)]
    pub(crate) progress: String,
    #[serde(default)]
    pub(crate) progress_value: Option<f64>,
    #[serde(default)]
    pub(crate) progress_determinate: bool,
    /// The operation's own streamed output, in producer order.
    ///
    /// Output provenance is part of the wire contract: the global stream is
    /// not an operation stream, and a monitor that borrowed `trace` or the
    /// global tail attributed unrelated output to whichever operation happened
    /// to be active. This field is the only operation-owned output source.
    #[serde(default)]
    pub(crate) output: Vec<String>,
}

impl ProjectionFrame {
    pub(crate) fn normalize(mut self) -> Result<Self, String> {
        match self.schema_version {
            NATIVE_BRIDGE_SCHEMA_VERSION => Ok(self),
            PREVIOUS_NATIVE_BRIDGE_SCHEMA_VERSION => {
                // v5 has defaults for the v6 additions (`output` is an
                // operation-owned field that old producers simply omitted), so
                // normalize it explicitly rather than treating arbitrary old
                // frames as current.
                self.schema_version = NATIVE_BRIDGE_SCHEMA_VERSION;
                Ok(self)
            }
            LEGACY_NATIVE_BRIDGE_SCHEMA_VERSION => {
                self.schema_version = NATIVE_BRIDGE_SCHEMA_VERSION;
                Ok(self)
            }
            version => Err(format!(
                "unsupported native projection schema {version}; expected {NATIVE_BRIDGE_SCHEMA_VERSION}"
            )),
        }
    }
}

#[derive(Debug, Default, Deserialize, Clone)]
#[allow(dead_code)]
pub(crate) struct ProjectionEntity {
    pub(crate) id: String,
    #[serde(default)]
    pub(crate) kind: String,
    #[serde(default)]
    pub(crate) label: String,
    #[serde(default)]
    pub(crate) status: String,
    #[serde(default)]
    pub(crate) parent_id: Option<String>,
    #[serde(default)]
    pub(crate) metadata: serde_json::Value,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionAttention {
    #[serde(default)]
    pub(crate) id: String,
    #[serde(default)]
    pub(crate) approval_id: String,
    #[serde(default)]
    pub(crate) kind: String,
    #[serde(default)]
    pub(crate) severity: String,
    #[serde(default)]
    pub(crate) title: String,
    #[serde(default)]
    pub(crate) summary: String,
    #[serde(default)]
    pub(crate) requires_action: bool,
    #[serde(default)]
    pub(crate) scopes: Vec<String>,
    #[serde(default)]
    pub(crate) related_object_id: Option<String>,
}

/// The typed search-result projection: navigation structure is not match
/// evidence; this separates completed zero matches from no search at all.
#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionSearchResults {
    #[allow(dead_code)]
    #[serde(default)]
    pub(crate) identity: String,
    #[serde(default)]
    pub(crate) query: String,
    #[serde(default)]
    pub(crate) scope: String,
    #[serde(default)]
    pub(crate) status: String,
    #[serde(default)]
    pub(crate) results: Vec<ProjectionSearchResult>,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionSearchResult {
    #[serde(default)]
    pub(crate) id: String,
    #[serde(default)]
    pub(crate) path: String,
    #[allow(dead_code)]
    #[serde(default)]
    pub(crate) snippet: String,
    #[serde(default)]
    pub(crate) active: bool,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionOperation {
    #[serde(default)]
    pub(crate) id: String,
    #[serde(default)]
    pub(crate) capability: String,
    #[serde(default)]
    pub(crate) label: String,
    #[allow(dead_code)]
    #[serde(default)]
    pub(crate) operation: String,
    #[serde(default)]
    pub(crate) command: String,
    #[serde(default)]
    pub(crate) target: String,
    #[serde(default)]
    pub(crate) state: String,
    #[allow(dead_code)]
    #[serde(default)]
    pub(crate) action_kind: String,
    #[allow(dead_code)]
    #[serde(default)]
    pub(crate) mutation_state: String,
    #[allow(dead_code)]
    #[serde(default)]
    pub(crate) progress: String,
    #[serde(default)]
    pub(crate) progress_value: Option<f64>,
    #[serde(default)]
    pub(crate) progress_determinate: bool,
    /// The operation's own streamed output, in producer order.
    ///
    /// Output provenance is part of the wire contract: the global stream is
    /// not an operation stream, and a monitor that borrowed `trace` or the
    /// global tail attributed unrelated output to whichever operation happened
    /// to be active. This field is the only operation-owned output source.
    #[serde(default)]
    pub(crate) output: Vec<String>,
}

#[derive(Debug, Default, Deserialize, Clone)]
#[allow(dead_code)]
pub(crate) struct ProjectionCodeView {
    #[serde(default)]
    pub(crate) path: String,
    #[serde(default)]
    pub(crate) language: String,
    #[serde(default)]
    pub(crate) text: String,
    #[serde(default)]
    pub(crate) lines: Vec<String>,
    #[serde(default)]
    pub(crate) diff: Vec<String>,
    #[serde(default)]
    pub(crate) mutation_state: String,
    #[serde(default)]
    pub(crate) preview_truncated: bool,
    /// Positioned diff hunks, when the producer had positions to give.
    ///
    /// The string `diff` above cannot say where a removal happened: a removed
    /// line is not in the source window, so matching trimmed text against the
    /// window found nothing and the renderer appended it to the end. It also
    /// marked every duplicate of a changed line, collapsed whitespace-only
    /// edits, and could mistake a `@@` header for source. Each of those
    /// produced a plausible picture of the change that was not the change.
    ///
    /// These hunks carry the position on both sides, so the viewer places a
    /// removal where it happened. Empty is a meaningful answer: the producer
    /// had no positional information, and the renderer must not invent it.
    #[serde(default)]
    pub(crate) hunks: Vec<ProjectionDiffHunk>,
    /// The 1-based line number the source window starts at.
    ///
    /// The window is a slice of a longer file when `preview_truncated` is set,
    /// and numbering it from 1 would claim a position the line does not have.
    #[serde(default)]
    pub(crate) start_line: u32,
    /// The line Athena is currently on, when the diff reports one.
    ///
    /// The viewport follows this rather than assuming the last changed line is
    /// the cursor, which is a claim the producer never made.
    #[serde(default)]
    pub(crate) active_line: Option<u32>,
}

/// One contiguous run of changes, with the position it starts at.
#[derive(Debug, Default, Deserialize, Clone)]
#[serde(default)]
pub(crate) struct ProjectionDiffHunk {
    pub(crate) old_start: u32,
    pub(crate) new_start: u32,
    pub(crate) lines: Vec<ProjectionDiffLine>,
}

/// One diff line, with the position it occupies on each side.
///
/// An addition has only `new_line`; a removal only `old_line`; context has
/// both. That is what distinguishes a removal from an addition, and it is not
/// recoverable from the text.
#[derive(Debug, Default, Deserialize, Clone)]
#[serde(default)]
pub(crate) struct ProjectionDiffLine {
    pub(crate) kind: String,
    pub(crate) old_line: Option<u32>,
    pub(crate) new_line: Option<u32>,
    pub(crate) text: String,
}

#[derive(Debug, Default, Deserialize, Clone)]
#[allow(dead_code)]
pub(crate) struct ProjectionDiagnostic {
    #[serde(default)]
    pub(crate) path: String,
    #[serde(default)]
    pub(crate) line: Option<i64>,
    #[serde(default)]
    pub(crate) message: String,
    #[serde(default)]
    pub(crate) detail: String,
    #[serde(default)]
    pub(crate) expected: Option<serde_json::Value>,
    #[serde(default)]
    pub(crate) actual: Option<serde_json::Value>,
    #[serde(default)]
    pub(crate) severity: String,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionModelRequest {
    #[serde(default)]
    pub(crate) provider: String,
    #[serde(default)]
    pub(crate) model: String,
    #[serde(default)]
    pub(crate) role: String,
    #[serde(default)]
    pub(crate) request_id: String,
    #[serde(default)]
    pub(crate) status: String,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionTreeNode {
    #[serde(default)]
    pub(crate) id: String,
    #[serde(default)]
    pub(crate) kind: String,
    #[serde(default)]
    pub(crate) label: String,
    #[serde(default)]
    pub(crate) status: String,
    #[serde(default)]
    pub(crate) children: Vec<ProjectionTreeNode>,
    #[serde(default)]
    pub(crate) metadata: serde_json::Value,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionView {
    #[serde(default)]
    pub(crate) label: String,
    #[serde(default)]
    pub(crate) history: bool,
    #[serde(default)]
    pub(crate) history_label: String,
    #[serde(default)]
    pub(crate) live_label: String,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionVerification {
    #[serde(default)]
    pub(crate) status: String,
    #[serde(default)]
    pub(crate) checks: Vec<serde_json::Value>,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionFailure {
    #[serde(default)]
    pub(crate) reason: String,
    #[serde(default)]
    pub(crate) stage: String,
    #[serde(default)]
    pub(crate) kind: String,
}

#[derive(Debug, Default, Deserialize, Clone)]
pub(crate) struct ProjectionBuddy {
    #[serde(default)]
    pub(crate) state: String,
    #[serde(default)]
    pub(crate) anchor: String,
    #[serde(default)]
    pub(crate) status: String,
    #[serde(default)]
    pub(crate) character: String,
}

#[derive(Debug, Default, Clone)]
pub(crate) struct Projection {
    pub(crate) bridge_status: String,
    pub(crate) bridge_generation: u64,
    pub(crate) last_frame_sequence: u64,
    pub(crate) last_frame_at: Option<Instant>,
    pub(crate) stale: bool,
    pub(crate) title: String,
    pub(crate) status: String,
    pub(crate) self_host_phase: String,
    pub(crate) visual_mode: String,
    pub(crate) semantic_state: String,
    pub(crate) oi: Vec<String>,
    pub(crate) oi_history: VecDeque<Vec<String>>,
    pub(crate) history_index: Option<usize>,
    pub(crate) instruments: Vec<serde_json::Value>,
    pub(crate) system_status: String,
    pub(crate) network_status: String,
    pub(crate) activity_status: String,
    pub(crate) entities: Vec<ProjectionEntity>,
    pub(crate) workspace_entities: Vec<ProjectionEntity>,
    pub(crate) runtime_entities: Vec<ProjectionEntity>,
    pub(crate) alerts: Vec<String>,
    pub(crate) attention_items: Vec<ProjectionAttention>,
    pub(crate) attention_page: usize,
    pub(crate) active_operation: Option<ProjectionOperation>,
    pub(crate) current_action: Option<ProjectionAction>,
    pub(crate) code_view: Option<ProjectionCodeView>,
    pub(crate) diagnostics: Vec<ProjectionDiagnostic>,
    pub(crate) verification: ProjectionVerification,
    pub(crate) progress: Option<serde_json::Value>,
    pub(crate) buddy: Option<ProjectionBuddy>,
    pub(crate) model_request: Option<ProjectionModelRequest>,
    pub(crate) workspace_tree: Vec<ProjectionTreeNode>,
    pub(crate) search_results: Option<ProjectionSearchResults>,
    pub(crate) runtime_tree: Vec<ProjectionTreeNode>,
    pub(crate) artifact_expanded: bool, // presentation-only operator toggle
    pub(crate) trace: Vec<String>,
    pub(crate) stream_tail: Vec<String>,
    pub(crate) failure: ProjectionFailure,
    pub(crate) conversation: Vec<ProjectionMessage>,
    pub(crate) transcript_view: crate::render::transcript_scrollback::TranscriptView,
    pub(crate) layout: Option<serde_json::Value>,
    pub(crate) view: ProjectionView,
    pub(crate) animation: AnimationState,
}

#[derive(Clone, Copy, Debug, Default, Eq, PartialEq)]
pub(crate) enum VisualMode {
    #[default]
    Idle,
    Think,
    Respond,
    Inspect,
    Read,
    Search,
    Code,
    Execute,
    Test,
    Verify,
    Generate,
    Approval,
    Recover,
    Failure,
    Success,
}

impl VisualMode {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Idle => "idle",
            Self::Think => "think",
            Self::Respond => "respond",
            Self::Inspect => "inspect",
            Self::Read => "read",
            Self::Search => "search",
            Self::Code => "code",
            Self::Execute => "execute",
            Self::Test => "test",
            Self::Verify => "verify",
            Self::Generate => "generate",
            Self::Approval => "approval",
            Self::Recover => "recover",
            Self::Failure => "failure",
            Self::Success => "success",
        }
    }

    pub(crate) fn from_projection(projection: &Projection) -> Self {
        // `visual_mode` is selected by Python's canonical projection. The
        // semantic_state fallback exists only for legacy fixtures/frames.
        let raw = if !projection.visual_mode.is_empty() {
            projection.visual_mode.as_str()
        } else {
            projection.semantic_state.as_str()
        };
        Self::from_raw(raw)
    }

    pub(crate) fn from_raw(raw: &str) -> Self {
        match raw.to_ascii_lowercase().as_str() {
            "think" | "thinking" => Self::Think,
            "respond" => Self::Respond,
            "inspect" => Self::Inspect,
            "read" | "reading" => Self::Read,
            "search" | "searching" => Self::Search,
            "code" | "coding" => Self::Code,
            "execute" | "executing" | "tools" | "working" => Self::Execute,
            "test" | "testing" => Self::Test,
            "verify" | "verifying" => Self::Verify,
            "generate" | "generating" => Self::Generate,
            "approval" => Self::Approval,
            "recover" | "recovery" | "recovering" => Self::Recover,
            "failure" | "blocked" => Self::Failure,
            "success" | "successful" | "complete" | "completed" => Self::Success,
            _ => Self::Idle,
        }
    }

    pub(crate) fn is_active(self) -> bool {
        !matches!(
            self,
            Self::Idle | Self::Failure | Self::Approval | Self::Success
        )
    }

    /// Whether this mode should be redrawn at all. Continuous modes always
    /// need frames; one-shot modes animate until their own entrance settles.
    /// The duration lives in `render::timeline`, not duplicated as a threshold.
    pub(crate) fn is_animated(self, projection: &Projection) -> bool {
        if self == Self::Idle {
            return false;
        }
        if self.animates_continuously() {
            return true;
        }
        projection.animation.elapsed_since_mode() < crate::render::timeline::ENTRANCE_SECONDS
    }
}

#[allow(dead_code)]
impl Projection {
    pub(crate) fn apply(&mut self, frame: ProjectionFrame) {
        let animation_key = frame_animation_key(&frame);
        self.animation
            .observe(animation_key, self.last_frame_sequence);
        self.bridge_status = "CONNECTED".to_owned();
        self.stale = false;
        self.last_frame_sequence = self.last_frame_sequence.saturating_add(1);
        self.last_frame_at = Some(Instant::now());
        if let Some(title) = frame.title {
            self.title = title;
        }
        if let Some(status) = frame.status {
            self.status = status;
        }
        self.conversation = frame.conversation;
        // A selection indexes the previous layout, so new text invalidates it.
        // Scroll survives: a running conversation keeps following its tail
        // unless the operator deliberately scrolled back.
        self.transcript_view.selection = None;
        if let Some(self_host_phase) = frame.self_host_phase {
            self.self_host_phase = self_host_phase;
        }
        if let Some(visual_mode) = frame.visual_mode {
            self.visual_mode = visual_mode;
        }
        if let Some(semantic_state) = frame.semantic_state {
            self.semantic_state = semantic_state;
        }
        if !frame.oi.is_empty() {
            if self.oi != frame.oi {
                self.oi_history.push_back(frame.oi.clone());
                while self.oi_history.len() > 32 {
                    self.oi_history.pop_front();
                }
                self.history_index = None;
            }
            self.oi = frame.oi;
        }
        self.instruments = frame.instruments;
        if let Some(system_status) = frame.system_status {
            self.system_status = system_status;
        }
        if let Some(network_status) = frame.network_status {
            self.network_status = network_status;
        }
        if let Some(activity_status) = frame.activity_status {
            self.activity_status = activity_status;
        }
        if let Some(entities) = frame.entities {
            self.entities = entities;
        }
        self.workspace_entities = frame.workspace_entities.unwrap_or_default();
        self.runtime_entities = frame.runtime_entities.unwrap_or_default();
        if let Some(alerts) = frame.alerts {
            self.alerts = alerts;
        }
        self.attention_items = frame.attention_items.unwrap_or_default();
        self.active_operation = frame.active_operation;
        self.current_action = frame.current_action;
        self.code_view = frame.code_view;
        self.diagnostics = frame.diagnostics.unwrap_or_default();
        self.verification = frame.verification.unwrap_or_default();
        self.progress = frame.progress;
        self.buddy = frame.buddy;
        self.model_request = frame.model_request;
        self.workspace_tree = frame.workspace_tree.unwrap_or_default();
        self.search_results = frame.search_results;
        self.runtime_tree = frame.runtime_tree.unwrap_or_default();
        self.trace = frame.trace.unwrap_or_default();
        self.stream_tail = frame.stream_tail.unwrap_or_default();
        self.failure = frame.failure.unwrap_or_default();
        self.layout = frame.layout;
        self.view = frame.view.unwrap_or_default();
        if let Some(navigation) = frame.navigation {
            self.apply_navigation(navigation);
        }
    }

    pub(crate) fn bridge_error(&mut self, error: String) {
        self.bridge_status = format!("ERROR: {error}");
        self.stale = true;
    }

    pub(crate) fn bridge_lifecycle(&mut self, status: &str) {
        match status {
            "CONNECTING" => self.stale = true,
            "CONNECTED" if self.bridge_generation == 0 => self.bridge_generation = 1,
            "RECONNECTING" => {
                self.bridge_generation = self.bridge_generation.saturating_add(1);
                self.stale = true;
            }
            "DISCONNECTED" | "ERROR" => self.stale = true,
            _ => {}
        }
        if status == "ERROR" {
            self.bridge_status = "ERROR".to_owned();
        } else {
            self.bridge_status = status.to_owned();
        }
    }

    pub(crate) fn last_frame_age_ms(&self) -> Option<u128> {
        self.last_frame_at.map(|at| at.elapsed().as_millis())
    }

    pub(crate) fn advance_animation(&mut self, delta_seconds: f32) {
        self.animation.advance(delta_seconds);
    }

    pub(crate) fn apply_navigation(&mut self, navigation: ProjectionNavigation) {
        let pane = navigation.pane.to_ascii_lowercase();
        if !matches!(pane.as_str(), "oi" | "right" | "history") {
            return;
        }
        let direction = navigation.direction.to_ascii_lowercase();
        match direction.as_str() {
            "bottom" | "live" => {
                self.return_to_live_oi();
            }
            "up" => {
                for _ in 0..navigation.amount.clamp(1, 32) {
                    self.cycle_oi_history(-1);
                }
            }
            "down" => {
                for _ in 0..navigation.amount.clamp(1, 32) {
                    self.cycle_oi_history(1);
                }
            }
            _ => {}
        }
    }

    /// The family episode key for this projection's current mode.
    pub(crate) fn animation_key(&self) -> String {
        format!("{:?}", VisualMode::from_projection(self).family())
    }

    pub(crate) fn cycle_oi_history(&mut self, delta: i32) -> bool {
        let len = self.oi_history.len();
        if len <= 1 {
            return false;
        }
        let live = len as i32;
        // The live view is positioned immediately after the newest retained
        // frame. One wheel step toward history should therefore reveal the
        // previous frame, while one step toward live returns to the stream.
        let current = self
            .history_index
            .map_or((len - 1) as i32, |index| index as i32);
        let next = (current + delta).rem_euclid(live + 1);
        self.history_index = (next < live).then_some(next as usize);
        true
    }

    pub(crate) fn return_to_live_oi(&mut self) -> bool {
        let changed = self.history_index.is_some();
        self.history_index = None;
        changed
    }

    pub(crate) fn display_oi(&self) -> &[String] {
        self.history_index
            .and_then(|index| self.oi_history.get(index).map(Vec::as_slice))
            .unwrap_or(&self.oi)
    }

    pub(crate) fn navigation_value(&self) -> f32 {
        if let Some(index) = self.history_index {
            let count = self.oi_history.len().saturating_sub(1).max(1);
            return index as f32 / count as f32;
        }
        // Shares the rail's page size; this hardcoded 3, so five pending
        // approvals claimed two pages and the encoder hid four.
        let page_count = crate::render::oi::attention_page_count(self);
        if page_count > 1 {
            return self.attention_page.min(page_count - 1) as f32 / (page_count - 1) as f32;
        }
        0.5
    }
}
