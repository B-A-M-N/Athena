//! Presentation clocks: what is animating, and on which boundary.
//!
//! # Why this is its own module
//!
//! The schema's job is to describe what the projection *is*. The animation
//! state describes how long the presentation has been in its current moment,
//! and it grew two more clocks beside the first: a family clock, a mode clock
//! and an event clock. Three clocks in a struct that also carries every field
//! of the bridge DTO is how the crate's size ratchet was tripped, and it is
//! also how the two were confused with each other in the first place.
//!
//! # The three boundaries
//!
//! | clock | resets when | what it drives |
//! |---|---|---|
//! | family | the visual *family* changes | the scene's shared motion |
//! | mode | the visual *mode* changes | the entrance one-shot, the pose transition |
//! | event | the *event identity* changes | the reorientation inside a family |
//!
//! The family clock is deliberately broad: Code, Execute, Test and Verify are
//! one `VisualFamily::Work`, so a task moving through them does not restart the
//! scene's shared motion. That is the right behaviour for a family, and it is
//! also why a family clock alone is not enough - with only that clock, no
//! animation episode ever learns that a *new operation* began inside the same
//! family. The mode and event clocks supply exactly the boundaries the family
//! key omits, and nothing else.

use crate::{ProjectionFrame, VisualMode};

#[derive(Debug, Default, Clone)]
pub(crate) struct AnimationState {
    /// The family episode key. Deliberately broad.
    ///
    /// Code, Execute, Test and Verify are one `VisualFamily::Work`, so a task
    /// moving through them does not restart the scene's shared motion state.
    /// That intent is right, and it is also why this alone is not enough: with
    /// only a family key, no animation episode ever learns that a *new*
    /// operation started inside the same family. The mode and event clocks
    /// below supply the boundaries this key deliberately omits.
    pub(crate) key: String,
    pub(crate) entered_at_sequence: u64,
    /// The visual mode this frame is presenting.
    ///
    /// Tracked separately from `key` so a mode change can restart the entrance
    /// without restarting the family.
    pub(crate) mode: VisualMode,
    /// Seconds since the current mode began.
    ///
    /// Advanced by the same delta as the family clock, so it needs no wall
    /// clock and cannot drift from it.
    pub(crate) mode_elapsed: f32,
    /// The current event identity, and how long it has been running.
    ///
    /// An event is the stable identity of what is being done - the operation,
    /// the file, the visible approval. It changes when Athena starts something
    /// new inside the same family, which is what starts a new reorientation
    /// without restarting locomotion.
    pub(crate) event: u64,
    pub(crate) event_elapsed: f32,
    pub(crate) elapsed: f32,
    pub(crate) transition_progress: f32,
    pub(crate) cursor_phase: f32,
    pub(crate) scan_phase: f32,
    pub(crate) pulse_phase: f32,
    pub(crate) grid_phase: f32,
    pub(crate) code_reveal: f32,
    pub(crate) activity_phase: f32,
}

impl AnimationState {
    /// Seconds since the current mode began.
    ///
    /// Read by `VisualMode::is_animated` to decide whether a one-shot entrance
    /// is still running. It is the mode's own age, not the family's, which is
    /// what makes a mode that begins late in an ongoing family still animate.
    pub(crate) fn elapsed_since_mode(&self) -> f32 {
        self.mode_elapsed
    }

    /// Seconds since the current event began.
    pub(crate) fn elapsed_since_event(&self) -> f32 {
        self.event_elapsed
    }

    pub(crate) fn observe(&mut self, key: String, frame_sequence: u64) {
        if key == self.key {
            return;
        }
        self.key = key;
        self.entered_at_sequence = frame_sequence;
        self.elapsed = 0.0;
        self.transition_progress = 0.0;
        self.cursor_phase = 0.0;
        self.scan_phase = 0.0;
        self.pulse_phase = 0.0;
        self.grid_phase = 0.0;
        self.code_reveal = 0.0;
        self.activity_phase = 0.0;
    }

    /// Record the mode and event for this frame, without resetting the family.
    ///
    /// Separate from `observe` because they answer a different question. The
    /// family key asks "is this the same piece of work?"; the mode and event
    /// ask "is this the same moment?". A task moving code -> execute -> test
    /// keeps one family clock, so a pose transition (mode) and a reorientation
    /// (event) can each have their own boundary inside it, while locomotion
    /// stays continuous across all three.
    pub(crate) fn observe_moment(&mut self, mode: VisualMode, event: u64) {
        if self.mode != mode {
            self.mode = mode;
            self.mode_elapsed = 0.0;
        }
        if self.event != event {
            self.event = event;
            self.event_elapsed = 0.0;
        }
    }

    pub(crate) fn advance(&mut self, delta_seconds: f32) {
        if !delta_seconds.is_finite() || delta_seconds <= 0.0 {
            return;
        }
        self.elapsed += delta_seconds;
        self.mode_elapsed += delta_seconds;
        self.event_elapsed += delta_seconds;
        self.transition_progress = (self.elapsed / 0.42).clamp(0.0, 1.0);
        self.cursor_phase = (self.cursor_phase + delta_seconds * 1.10).fract();
        self.scan_phase = (self.scan_phase + delta_seconds * 0.70).fract();
        self.pulse_phase = (self.pulse_phase + delta_seconds * 0.90).fract();
        self.grid_phase = (self.grid_phase + delta_seconds * 0.35).fract();
        self.code_reveal = (self.code_reveal + delta_seconds / 0.70).clamp(0.0, 1.0);
        self.activity_phase = (self.activity_phase + delta_seconds * 0.42).fract();
    }
}

#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum VisualFamily {
    Idle,
    Cognition,
    Research,
    Work,
    Approval,
    Failure,
    Recovery,
    Success,
}

impl VisualMode {
    pub(crate) fn family(self) -> VisualFamily {
        match self {
            Self::Idle => VisualFamily::Idle,
            Self::Think | Self::Respond => VisualFamily::Cognition,
            Self::Inspect | Self::Search | Self::Read => VisualFamily::Research,
            Self::Code | Self::Execute | Self::Test | Self::Verify | Self::Generate => {
                VisualFamily::Work
            }
            Self::Approval => VisualFamily::Approval,
            Self::Failure => VisualFamily::Failure,
            Self::Recover => VisualFamily::Recovery,
            Self::Success => VisualFamily::Success,
        }
    }
}

pub(crate) fn frame_animation_key(frame: &ProjectionFrame) -> String {
    let mode = VisualMode::from_raw(
        frame
            .visual_mode
            .as_deref()
            .filter(|value| !value.is_empty())
            .or(frame.semantic_state.as_deref())
            .unwrap_or_default(),
    );
    // The global animation is one continuous family episode. Operation IDs
    // change as a task moves between code, execute, test, and verify; they
    // must not restart the scene's shared motion state.
    format!("{:?}", mode.family())
}
