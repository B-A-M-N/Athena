//! One presentation plan per frame, shared by the scene and the character.
//!
//! # Why this exists
//!
//! The scene pass and the character pass used to be two independent animations
//! that happened to land in the same framebuffer. `draw_scene_contents` chose a
//! scene from the visual mode and drew its event visualisation; some distance
//! later it called `draw_buddy`, which chose a pose from a *state string* and
//! animated it on a *different clock*. Search drew a sweep through the
//! workspace while the Owl leaned at its own cadence. Approval filled its gate
//! while the character was already standing in the approval pose. Nothing
//! coordinated them, so the display could be maximally legible and still read
//! as a mascot pasted onto a scene.
//!
//! The target is one sequence:
//!
//! ```text
//! projection truth -> one choreography plan -> one presentation timeline
//!                  -> scene artefact + character reacting to the same event
//!                  -> final dot-matrix rasterisation
//! ```
//!
//! # What this module may and may not decide
//!
//! It may not invent semantic truth. The Python projection stays authoritative
//! for *what* is happening; this module only derives *presentation
//! relationships* from facts the projection already carries: which entity is
//! active, which file is open, which verification checks are reported running,
//! which approval is visible. It never decides that Athena is doing something
//! the projection did not say.
//!
//! It may not place the character. `composition.rs` owns which regions are
//! reserved and where the character's home is; choreography can shape posture,
//! orientation and the *preferred* anchor, but every placement still passes
//! through the collision authority. Choreography is a plan, not a second
//! placement system.

use super::super::timeline::PresentationClock;
use crate::{Projection, VisualMode};

/// The easing curve a transition follows, in [0, 1].
///
/// A smoothstep, not a cubic ease-out. An ease-out leaves the old pose at full
/// speed and then decelerates hard into the new one, which at a 260ms duration
/// reads as a jump followed by a drift - the pose appears to arrive before it
/// has started moving. A smoothstep starts and ends with zero velocity, so the
/// character eases out of the old pose and into the new one symmetrically, and
/// the whole window is the movement.
///
/// Exposed rather than inlined so the property is testable on its own, and so
/// the timeline and the choreography cannot each pick a different curve for
/// what is meant to be the same gesture.
pub(crate) fn ease(t: f32) -> f32 {
    let t = if t.is_finite() {
        t.clamp(0.0, 1.0)
    } else {
        1.0
    };
    t * t * (3.0 - 2.0 * t)
}

/// The character-semantics a pose expresses, independent of species.
///
/// Cat, Bot and the Owl each have their own geometric vocabulary - a mask
/// transform, a mask transform, and a procedural dot field - but they are all
/// describing the same six words. Defining them once here is what keeps the
/// three from drifting again: previously each species grew its own posture
/// table in its own module, and the Owl's `for_state` fell through to `RESTING`
/// for states the sprites handled, so a streaming response left the default
/// character visibly idle.
///
/// The units are deliberately dimensionless. Each species maps them through
/// its own transform - the Owl's `lean` is a fraction of the field width, a
/// sprite's is a count of cells - and the conversion lives with the species,
/// where the geometry it depends on is defined.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct Kinematics {
    /// How far the body settles toward its base. Higher is lower.
    pub(crate) crouch: f32,
    /// How far the upper body turns toward the work, and which way.
    pub(crate) lean: f32,
    /// How far the body rises off its resting height.
    pub(crate) lift: f32,
    /// How far the character reaches toward its subject.
    pub(crate) reach: f32,
    /// How restless the pose is: the multiplier on ambient motion.
    pub(crate) energy: f32,
    /// How sharply the face/eyes light.
    pub(crate) focus: f32,
}

impl Kinematics {
    pub(crate) const RESTING: Self = Self {
        crouch: 0.0,
        lean: 0.0,
        lift: 0.0,
        reach: 1.0,
        energy: 1.0,
        focus: 1.0,
    };

    /// Linear blend toward `other`, at `t`.
    ///
    /// Used by the pose transition: geometry eases, so a change from coding to
    /// executing is a movement rather than a cut. Colour is deliberately *not*
    /// blended this way - see `BuddyPresentation` - because an operator who
    /// needs to know a run failed must see red on the frame it fails.
    pub(crate) fn lerp(self, other: Self, t: f32) -> Self {
        let t = if t.is_finite() {
            t.clamp(0.0, 1.0)
        } else {
            1.0
        };
        // Return the endpoints verbatim. A mix computed as `a + (b - a) * 1.0`
        // is `a + (b - a)`, which in f32 is not always exactly `b`: a settled
        // character was left a fraction of a unit off its authored pose
        // forever, and testing and verifying differ by less than that. Exact
        // endpoints are a property the transition depends on, not a nicety.
        if t <= 0.0 {
            return self;
        }
        if t >= 1.0 {
            return other;
        }
        let mix = |a: f32, b: f32| a + (b - a) * t;
        Self {
            crouch: mix(self.crouch, other.crouch),
            lean: mix(self.lean, other.lean),
            lift: mix(self.lift, other.lift),
            reach: mix(self.reach, other.reach),
            energy: mix(self.energy, other.energy),
            focus: mix(self.focus, other.focus),
        }
    }

    /// Whether two poses are close enough that a transition to `other` is
    /// not worth animating.
    ///
    /// Read by the transition tests to assert that the character is genuinely
    /// mid-blend rather than already at one of the two endpoints - the property
    /// that distinguishes an animated transition from a cut. The render path
    /// blends unconditionally, which is correct: a pose that is already at its
    /// target blends to itself.
    #[cfg_attr(not(test), allow(dead_code))]
    pub(crate) fn is_near(self, other: Self) -> bool {
        (self.crouch - other.crouch).abs() < 0.005
            && (self.lean - other.lean).abs() < 0.005
            && (self.lift - other.lift).abs() < 0.005
            && (self.reach - other.reach).abs() < 0.005
    }
}

/// What the character is doing, as a short stable token.
///
/// This is the *semantic* pose, before any interpolation. It is recorded in
/// telemetry so a gate can assert which pose the character was in on a given
/// frame, rather than inferring it from a silhouette.
#[derive(Clone, Copy, Debug, Eq, PartialEq)]
pub(crate) enum CharacterBeat {
    Idle,
    Listening,
    Thinking,
    Inspecting,
    Searching,
    Reading,
    Coding,
    Executing,
    Generating,
    Responding,
    Testing,
    Verifying,
    Approval,
    Failure,
    Recovering,
    Success,
}

impl CharacterBeat {
    pub(crate) fn as_str(self) -> &'static str {
        match self {
            Self::Idle => "idle",
            Self::Listening => "listening",
            Self::Thinking => "thinking",
            Self::Inspecting => "inspecting",
            Self::Searching => "searching",
            Self::Reading => "reading",
            Self::Coding => "coding",
            Self::Executing => "executing",
            Self::Generating => "generating",
            Self::Responding => "responding",
            Self::Testing => "testing",
            Self::Verifying => "verifying",
            Self::Approval => "approval",
            Self::Failure => "failure",
            Self::Recovering => "recovering",
            Self::Success => "success",
        }
    }

    /// The beat for a semantic state string, from the projection.
    ///
    /// Complete by construction. `VisualMode::Respond` and
    /// `VisualMode::Generate` are real modes the frame loop treats as animated
    /// and asks for frames for, and neither had a pose: the string fell through
    /// to `Idle` for the sprites and to `RESTING` for the Owl, so an OI
    /// actively streaming a response or generating output showed a character
    /// standing at rest. A mode that costs frames must have something to show
    /// in them.
    pub(crate) fn for_state(state: &str) -> Self {
        match state.to_ascii_lowercase().as_str() {
            "listen" | "listening" => Self::Listening,
            "think" | "thinking" => Self::Thinking,
            "inspect" | "inspecting" => Self::Inspecting,
            "search" | "searching" => Self::Searching,
            "read" | "reading" => Self::Reading,
            "code" | "coding" => Self::Coding,
            "execute" | "executing" | "working" | "tools" => Self::Executing,
            "generate" | "generating" => Self::Generating,
            "respond" | "responding" => Self::Responding,
            "test" | "testing" => Self::Testing,
            "verify" | "verifying" => Self::Verifying,
            "approval" | "awaiting_approval" => Self::Approval,
            "failure" | "blocked" | "error" => Self::Failure,
            "recover" | "recovering" | "retry" | "retrying" => Self::Recovering,
            "success" | "complete" | "completed" => Self::Success,
            _ => Self::Idle,
        }
    }

    /// The beat for a visual mode, for callers that hold a mode and not a
    /// state string.
    ///
    /// `choreograph` prefers the projection's own state string, which is more
    /// specific than the mode and can name a different activity within the same
    /// mode. This mapping is the fallback contract, and the tests use it to
    /// check that the two tables have not drifted - which is only possible while
    /// both exist.
    #[cfg_attr(not(test), allow(dead_code))]
    pub(crate) fn for_mode(mode: VisualMode) -> Self {
        match mode {
            VisualMode::Idle => Self::Idle,
            VisualMode::Think => Self::Thinking,
            VisualMode::Respond => Self::Responding,
            VisualMode::Inspect => Self::Inspecting,
            VisualMode::Search => Self::Searching,
            VisualMode::Read => Self::Reading,
            VisualMode::Code => Self::Coding,
            VisualMode::Execute => Self::Executing,
            VisualMode::Generate => Self::Generating,
            VisualMode::Test => Self::Testing,
            VisualMode::Verify => Self::Verifying,
            VisualMode::Approval => Self::Approval,
            VisualMode::Failure => Self::Failure,
            VisualMode::Recover => Self::Recovering,
            VisualMode::Success => Self::Success,
        }
    }
}

/// The scene's half of the plan: what the world is doing this frame.
///
/// Each field is a *presentation relationship* derived from a fact the
/// projection carries, never a new fact.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct SceneBeat {
    /// Stable identity of the thing this frame is about.
    ///
    /// Built from the mode plus the identity of the active work - the operation
    /// id, the current action's kind and target, the open file, the visible
    /// approval, the verification entity. It deliberately excludes progress
    /// values and every other quantity that changes on every projection update,
    /// because a key that changed each frame would restart the animation on each
    /// frame. A new *event* changes the key; a new *number* does not.
    pub(crate) event_key: String,
    /// The character's semantic pose for this beat.
    pub(crate) beat: CharacterBeat,
    /// Where the character should orient, in logical scene coordinates.
    ///
    /// `None` when the projection identifies no subject - the character keeps
    /// its current facing rather than turning toward invented geometry.
    pub(crate) subject: Option<(f32, f32)>,
    /// How much of the current transition has elapsed, in [0, 1].
    ///
    /// Drives entrance and settle one-shots: the approval gate filling, the
    /// failure recoil, the success completion. It is a *one-shot* and does not
    /// loop, so the scene can stop asking for frames once it has settled.
    pub(crate) entrance: f32,
    /// A looping phase for effects that genuinely cycle, such as a scan sweep
    /// or packet travel.
    pub(crate) loop_phase: f32,
    /// Which verification checks the projection reports as still running.
    ///
    /// The test scene used to accept a phase and ignore it, drawing a static
    /// diagram of checks in arbitrary order while the frame loop rendered
    /// continuous frames for it. Now the running checks are named, and the
    /// scene animates exactly those - so activity is projected outward to the
    /// work that is actually in flight, not to a rotating decoration.
    pub(crate) running_checks: Vec<String>,
    /// The evidence the projection reports for a verification pass.
    ///
    /// Distinguishes verifying from testing: testing projects activity outward
    /// to running checks, verification consolidates reported evidence inward.
    pub(crate) evidence_checks: Vec<String>,
}

/// Build the frame's plan from the projection.
///
/// Pure and total: it reads the projection and returns a plan, so it can be
/// tested without a framebuffer and it cannot have side effects that make the
/// test meaningless.
pub(crate) fn choreograph(
    projection: &Projection,
    clock: &PresentationClock,
    surface_plan: &super::surface_plan::SceneSurfacePlan,
) -> SceneBeat {
    let mode = VisualMode::from_projection(projection);
    let state = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.state.as_str())
        .filter(|state| !state.is_empty())
        .unwrap_or_else(|| mode.as_str());
    let status = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.status.as_str())
        .filter(|status| !status.is_empty())
        .unwrap_or(projection.status.as_str());

    // A consequential status owns the beat outright: the operator has to read
    // what happened to her before they read what she is doing.
    let beat = if status_is_consequential(status) {
        CharacterBeat::for_state(status)
    } else {
        CharacterBeat::for_state(state)
    };

    let (running_checks, evidence_checks) = verification_split(projection, mode);

    SceneBeat {
        event_key: event_key(projection, mode),
        beat,
        subject: subject_of(projection, mode, surface_plan),
        entrance: clock.mode_entrance,
        loop_phase: clock.mode_loop,
        running_checks,
        evidence_checks,
    }
}

/// Separate the checks the projection says are still running from the ones it
/// reports as evidence.
///
/// The two sets drive visibly different animation, and the difference has to
/// come from `verification.checks` rather than from a mode name: "testing"
/// animates outward to the gates in flight, "verifying" consolidates inward
/// over the evidence already reported.
fn verification_split(projection: &Projection, mode: VisualMode) -> (Vec<String>, Vec<String>) {
    if !matches!(mode, VisualMode::Test | VisualMode::Verify) {
        return (Vec::new(), Vec::new());
    }
    let mut running = Vec::new();
    let mut evidence = Vec::new();
    for check in &projection.verification.checks {
        let status = super::scenes::check_status(check);
        let id = check
            .get("id")
            .and_then(serde_json::Value::as_str)
            .map(str::to_owned)
            .unwrap_or_default();
        if status == "passed" || status == "failed" {
            evidence.push(id);
        } else if status == "running" {
            running.push(id);
        }
    }
    (running, evidence)
}

/// The subject the character orients toward, if the projection names one.
///
/// Only modes whose subject the projection actually identifies. A scan sweep
/// over the workspace tree, a caret on the open file, a halo on the running
/// entity, a gate across the awaited operation: each of those has a real
/// referent, and the character turns toward that same referent. Where the
/// projection names nothing - a search over no tree, a response with no
/// subject - there is nothing to turn toward, and the character keeps its
/// current facing rather than aiming at invented geometry.
fn subject_of(
    projection: &Projection,
    mode: VisualMode,
    plan: &super::surface_plan::SceneSurfacePlan,
) -> Option<(f32, f32)> {
    // The subject is the *planned artifact rectangle*, not an entity index.
    // The previous version returned `(entity_index, 0.0)` - not a scene
    // coordinate at all - so the character's lean and gaze were meaningless
    // numbers that happened to fit in the field. Resolving from the same
    // surface plan every scene drawer consumes means the character orients
    // toward the rectangle the operator is actually reading.
    if !plan.has_primary {
        return None;
    }
    let panel = plan.primary;
    let centre = (panel.x + panel.width / 2.0, panel.y + panel.height / 2.0);
    match mode {
        VisualMode::Code | VisualMode::Read => projection
            .code_view
            .as_ref()
            .filter(|view| !view.path.is_empty())
            .map(|_| centre),
        VisualMode::Execute | VisualMode::Generate | VisualMode::Recover => {
            projection.active_operation.as_ref().map(|_| centre)
        }
        VisualMode::Search | VisualMode::Inspect => Some(centre),
        VisualMode::Test | VisualMode::Verify => Some(centre),
        VisualMode::Approval | VisualMode::Failure => Some(centre),
        _ => None,
    }
}

/// Stable identity of the event the frame belongs to.
///
/// This is the key that lets an animation episode know that *Athena began doing
/// X* without restarting the whole motion clock. The broad family key
/// (`frame_animation_key`) deliberately ignores operation identity so that
/// code -> execute -> test does not restart the scene's shared motion; that is
/// the right call for a family, and it leaves no episode boundary at all inside
/// a family. This key supplies the missing boundary: it changes when the
/// subject changes and not when a counter does.
///
/// Every component is a stable typed identity string from the projection. The
/// whole projection is not hashed and no streaming progress value is included,
/// because either would change the key on every update and defeat the purpose.
pub(crate) fn event_key(projection: &Projection, mode: VisualMode) -> String {
    let operation = projection
        .active_operation
        .as_ref()
        .map(|operation| operation.id.as_str())
        .unwrap_or_default();
    let action = projection
        .current_action
        .as_ref()
        .map(|action| format!("{}/{}", action.kind, action.target))
        .unwrap_or_default();
    let file = projection
        .code_view
        .as_ref()
        .map(|view| view.path.as_str())
        .unwrap_or_default();
    let approval = projection
        .attention_items
        .iter()
        .find(|item| item.requires_action)
        .map(|item| item.approval_id.as_str())
        .unwrap_or_default();
    let verification = if mode == VisualMode::Verify || mode == VisualMode::Test {
        projection.verification.status.as_str()
    } else {
        ""
    };
    format!(
        "{}|{operation}|{action}|{file}|{approval}|{verification}",
        mode.as_str()
    )
}

/// A stable, copyable identity for the current event.
///
/// The same identity as `event_key`, as a `u64` so the presentation clock can
/// be `Copy` - it is built and compared every frame, and a per-frame value
/// that allocates a `String` to carry a boolean's worth of information is a
/// cost with no benefit. FNV-1a over the *stable identity string only*: no
/// progress value, no streaming counter, no whole-projection hash. Two frames
/// that differ only in a number produce the same id, which is the property the
/// event key exists to have.
pub(crate) fn event_id(projection: &Projection, mode: VisualMode) -> u64 {
    let key = event_key(projection, mode);
    let mut hash = 0xcbf2_9ce4_8422_2325_u64;
    for byte in key.as_bytes() {
        hash ^= u64::from(*byte);
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

/// True when a status word demands a treatment that outranks the routine one.
///
/// Mirrors `render::buddy::status_is_consequential` and
/// `owl_field::owl_status_is_consequential`. Both of those are private to their
/// modules; rather than reach across into either, the predicate is stated here
/// and the two modules keep theirs as the drawing-path copies. The three agree
/// because they are the same list, and the tests below check that they have not
/// diverged.
pub(crate) fn status_is_consequential(status: &str) -> bool {
    matches!(
        status.to_ascii_uppercase().as_str(),
        "FAILURE" | "BLOCKED" | "ERROR" | "APPROVAL" | "AWAITING_APPROVAL"
    )
}

#[cfg(test)]
mod beat_coverage_tests {
    use super::*;

    /// Every animated visual mode must produce a beat that is *not* idle.
    ///
    /// `Respond` and `Generate` are real modes: the frame loop treats them as
    /// animated and requests continuous frames for them. Neither had a pose
    /// mapping, so the state string fell through to `Idle` for the sprites and
    /// to `RESTING` for the Owl. The OI could be actively streaming a response,
    /// with the scene drawing, the caret moving and frames being presented, and
    /// the character would stand at rest in the middle of it. A mode that
    /// costs frames must have something to show in them.
    #[test]
    fn every_animated_mode_has_a_distinct_beat() {
        let animated = [
            VisualMode::Think,
            VisualMode::Respond,
            VisualMode::Inspect,
            VisualMode::Search,
            VisualMode::Read,
            VisualMode::Code,
            VisualMode::Execute,
            VisualMode::Generate,
            VisualMode::Test,
            VisualMode::Verify,
            VisualMode::Recover,
        ];
        for mode in animated {
            let beat = CharacterBeat::for_mode(mode);
            assert_ne!(
                beat,
                CharacterBeat::Idle,
                "{} is animated but has no beat of its own; it renders as idle",
                mode.as_str()
            );
        }
        // And they are distinguishable from one another, so the reader can tell
        // responding from generating from thinking.
        let mut seen: Vec<CharacterBeat> = Vec::new();
        for mode in animated {
            let beat = CharacterBeat::for_mode(mode);
            assert!(
                !seen.contains(&beat),
                "{} reuses another mode's beat",
                mode.as_str()
            );
            seen.push(beat);
        }
    }

    /// The state-string mapping and the mode mapping must agree.
    ///
    /// Two tables producing the same vocabulary is a drift risk. Where the mode
    /// name and the state name are the same word - which is the normal case -
    /// they must resolve to the same beat, or a frame routed through one path
    /// and a frame routed through the other would animate differently for the
    /// same underlying situation.
    #[test]
    fn the_state_and_mode_mappings_agree() {
        for mode in [
            VisualMode::Think,
            VisualMode::Inspect,
            VisualMode::Search,
            VisualMode::Read,
            VisualMode::Code,
            VisualMode::Execute,
            VisualMode::Generate,
            VisualMode::Test,
            VisualMode::Verify,
            VisualMode::Recover,
            VisualMode::Failure,
            VisualMode::Approval,
            VisualMode::Success,
            VisualMode::Idle,
        ] {
            let by_mode = CharacterBeat::for_mode(mode);
            let by_state = CharacterBeat::for_state(mode.as_str());
            // `respond` is the one mode whose name is not a state word, so it
            // is checked explicitly below instead of being excused here.
            if mode == VisualMode::Respond {
                continue;
            }
            assert_eq!(
                by_mode,
                by_state,
                "{} maps to two different beats depending on the path",
                mode.as_str()
            );
        }
        assert_eq!(
            CharacterBeat::for_state("respond"),
            CharacterBeat::Responding
        );
    }

    /// The consequential-status predicate must not have drifted from the two
    /// copies the drawing path keeps.
    #[test]
    fn the_consequential_status_list_has_not_diverged() {
        for status in [
            "FAILURE",
            "BLOCKED",
            "ERROR",
            "APPROVAL",
            "AWAITING_APPROVAL",
            "failure",
            "blocked",
        ] {
            assert!(
                status_is_consequential(status),
                "{status} is consequential here but the drawing path may not agree"
            );
            assert!(
                crate::render::buddy::status_is_consequential(status),
                "{status} is consequential to the Owl's own table; the two lists \\
                 have diverged"
            );
        }
        for status in ["ACTIVE", "READY", "coding", "", "running", "complete"] {
            assert!(
                !status_is_consequential(status),
                "{status} must not be treated as consequential"
            );
            assert!(
                !crate::render::buddy::status_is_consequential(status),
                "{status} is consequential to the Owl's table but not here; the \\
                 two lists have diverged"
            );
        }
    }
}

#[cfg(test)]
mod event_key_tests {
    use super::*;
    use crate::{ProjectionAction, ProjectionAttention, ProjectionOperation};

    fn operation(id: &str, progress: f32) -> ProjectionOperation {
        ProjectionOperation {
            id: id.to_owned(),
            progress_value: Some(f64::from(progress)),
            progress: format!("{progress}"),
            ..ProjectionOperation::default()
        }
    }

    /// A counter moving must not start a new event.
    ///
    /// The whole point of a separate event key is that an animation episode can
    /// tell "Athena began doing X" from "Athena's progress advanced". Hashing
    /// the projection, or including a progress value, makes the key change on
    /// every update and the episode restarts on every frame - which is
    /// indistinguishable from no key at all.
    #[test]
    fn progress_changes_do_not_start_a_new_event() {
        let early = Projection {
            active_operation: Some(operation("op-1", 0.1)),
            ..Projection::default()
        };
        let late = Projection {
            active_operation: Some(operation("op-1", 0.9)),
            ..Projection::default()
        };
        assert_eq!(
            event_key(&early, VisualMode::Execute),
            event_key(&late, VisualMode::Execute),
            "a progress value restarted the event episode"
        );
    }

    /// A different operation is a different event.
    #[test]
    fn a_new_operation_starts_a_new_event() {
        let first = Projection {
            active_operation: Some(operation("op-1", 0.5)),
            ..Projection::default()
        };
        let second = Projection {
            active_operation: Some(operation("op-2", 0.5)),
            ..Projection::default()
        };
        assert_ne!(
            event_key(&first, VisualMode::Execute),
            event_key(&second, VisualMode::Execute)
        );
    }

    /// The event key must not be the family key.
    ///
    /// `frame_animation_key` deliberately treats Code, Execute, Test and Verify
    /// as one family so that a task moving through them does not restart the
    /// scene's shared motion. That is right for a family and leaves no episode
    /// boundary inside one. These two are deliberately different keys for
    /// deliberately different jobs; if they ever became the same value, one of
    /// the two reasons for having them would be gone.
    #[test]
    fn the_event_key_is_finer_than_the_family_key() {
        let coding = Projection {
            visual_mode: "code".to_owned(),
            active_operation: Some(operation("op-1", 0.0)),
            ..Projection::default()
        };
        let executing = Projection {
            visual_mode: "execute".to_owned(),
            active_operation: Some(operation("op-1", 0.0)),
            ..Projection::default()
        };
        // Same family: the family key would not distinguish them.
        assert_eq!(
            VisualMode::Code.family(),
            VisualMode::Execute.family(),
            "the fixture must keep both modes in the same family"
        );
        // Different event: the episode key must.
        assert_ne!(
            event_key(&coding, VisualMode::Code),
            event_key(&executing, VisualMode::Execute)
        );
    }

    /// The copyable id must agree with the readable key on every axis.
    #[test]
    fn the_event_id_agrees_with_the_event_key() {
        let early = Projection {
            active_operation: Some(operation("op-1", 0.1)),
            ..Projection::default()
        };
        let late = Projection {
            active_operation: Some(operation("op-1", 0.9)),
            ..Projection::default()
        };
        assert_eq!(
            event_id(&early, VisualMode::Execute),
            event_id(&late, VisualMode::Execute),
            "a progress value changed the event id"
        );
        let other = Projection {
            active_operation: Some(operation("op-2", 0.1)),
            ..Projection::default()
        };
        assert_ne!(
            event_id(&early, VisualMode::Execute),
            event_id(&other, VisualMode::Execute),
            "a new operation did not change the event id"
        );
        // And it is not a constant: a degenerate hash would pass the first two
        // checks and fail to distinguish anything.
        assert_ne!(event_id(&early, VisualMode::Execute), 0);
    }

    /// A visible approval is an event, and so is the file being worked on.
    #[test]
    fn approvals_and_files_are_part_of_the_identity() {
        let plain = Projection {
            visual_mode: "approval".to_owned(),
            ..Projection::default()
        };
        let waiting = Projection {
            visual_mode: "approval".to_owned(),
            attention_items: vec![ProjectionAttention {
                id: "approval:apr-1".to_owned(),
                approval_id: "apr-1".to_owned(),
                requires_action: true,
                ..ProjectionAttention::default()
            }],
            ..Projection::default()
        };
        assert_ne!(
            event_key(&plain, VisualMode::Approval),
            event_key(&waiting, VisualMode::Approval)
        );
        let with_file = Projection {
            visual_mode: "code".to_owned(),
            current_action: Some(ProjectionAction {
                kind: "code".to_owned(),
                target: "native/src/render/oi/compose.rs".to_owned(),
                ..ProjectionAction::default()
            }),
            ..Projection::default()
        };
        let other_file = Projection {
            visual_mode: "code".to_owned(),
            current_action: Some(ProjectionAction {
                kind: "code".to_owned(),
                target: "native/src/render/owl_field.rs".to_owned(),
                ..ProjectionAction::default()
            }),
            ..Projection::default()
        };
        assert_ne!(
            event_key(&with_file, VisualMode::Code),
            event_key(&other_file, VisualMode::Code),
            "the file being worked on must be part of the event identity"
        );
    }
}

#[cfg(test)]
mod kinematics_tests {
    use super::*;

    /// The transition must produce intermediate postures, not just endpoints.
    ///
    /// The poses were made distinct and readable - each has its own squash, lean
    /// and lift - but the values were *selected* instantaneously. Going from
    /// coding to executing began drawing the new posture on the next mode
    /// frame. That is a set of silhouettes, not motion between silhouettes. A
    /// lerp that is not strictly between its endpoints is not a transition.
    #[test]
    fn a_transition_produces_intermediate_postures() {
        let coding = Kinematics {
            crouch: 0.14,
            lean: 0.26,
            lift: 0.0,
            reach: 1.55,
            energy: 1.35,
            focus: 1.55,
        };
        let executing = Kinematics {
            crouch: -0.12,
            lean: 0.30,
            lift: -1.0,
            reach: 2.1,
            energy: 2.0,
            focus: 1.35,
        };
        let mut seen_strictly_between = 0;
        for step in 1..10 {
            let t = step as f32 / 10.0;
            let mid = coding.lerp(executing, t);
            // Every field must stay inside its own endpoint range: a blend that
            // overshot on one axis while another lagged is a posture that never
            // existed on either side of the transition.
            let fields: [(&str, f32, f32, f32); 6] = [
                ("crouch", mid.crouch, coding.crouch, executing.crouch),
                ("lean", mid.lean, coding.lean, executing.lean),
                ("reach", mid.reach, coding.reach, executing.reach),
                ("energy", mid.energy, coding.energy, executing.energy),
                ("focus", mid.focus, coding.focus, executing.focus),
                ("lift", mid.lift, coding.lift, executing.lift),
            ];
            for (name, value, a, b) in fields {
                let (lo, hi) = if a < b { (a, b) } else { (b, a) };
                assert!(
                    value >= lo - 1e-6 && value <= hi + 1e-6,
                    "{name} left its range at t={t}: {value} not in {lo}..{hi}"
                );
            }
            if mid.is_near(coding) || mid.is_near(executing) {
                continue;
            }
            seen_strictly_between += 1;
        }
        assert_eq!(
            seen_strictly_between, 9,
            "every interior sample must be a distinct intermediate posture"
        );
        // The endpoints themselves are the endpoints, not neighbours of them.
        assert_eq!(coding.lerp(executing, 0.0), coding);
        assert_eq!(coding.lerp(executing, 1.0), executing);
    }

    /// The transition must be slow at *both* ends.
    ///
    /// An ease-out leaves the old pose at full speed and decelerates hard into
    /// the new one, which at a 260ms duration reads as a jump followed by a
    /// drift: the pose appears to arrive before it has started moving. The
    /// smoothstep starts and ends with zero velocity, so the character eases
    /// out of the old pose and into the new one symmetrically and the whole
    /// window is the movement.
    #[test]
    fn the_pose_ease_is_slow_at_both_ends() {
        let at = |t: f32| ease(t);
        assert_eq!(at(0.0), 0.0);
        assert_eq!(at(1.0), 1.0);
        // The first tenth of the window covers a small fraction of the total.
        assert!(
            at(0.1) < 0.05,
            "the transition is already a fifth of the way out at t=0.1: {}",
            at(0.1)
        );
        // And the last tenth adds no more than the first, by symmetry.
        let early = at(0.1) - at(0.0);
        let late = at(1.0) - at(0.9);
        assert!(
            (late - early).abs() < 1e-6,
            "the ease is not symmetric: {early:.4} out, {late:.4} in"
        );
        // Monotone throughout, or the pose overshoots and comes back.
        for step in 0..64 {
            assert!(
                ease((step + 1) as f32 / 64.0) >= ease(step as f32 / 64.0),
                "the ease is not monotone at step {step}"
            );
        }
    }

    /// A non-finite interpolation weight must not produce NaN geometry, which
    /// would blank the character rather than merely mis-pose it.
    #[test]
    fn a_non_finite_blend_weight_still_yields_finite_kinematics() {
        let from = Kinematics::RESTING;
        let to = Kinematics {
            crouch: 0.5,
            lean: 0.25,
            ..Kinematics::RESTING
        };
        for t in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -3.0, 7.0] {
            let mid = from.lerp(to, t);
            assert!(
                mid.crouch.is_finite(),
                "crouch from t={t} was {}",
                mid.crouch
            );
            assert!(mid.lean.is_finite(), "lean from t={t} was {}", mid.lean);
        }
    }
}

#[cfg(test)]
mod spatial_subject_tests {
    use super::*;

    /// The subject is the planned artifact rectangle, not an entity index.
    ///
    /// The previous version returned `(entity_index, 0.0)`, which is not a
    /// scene coordinate at all. Resolving from the same plan every scene
    /// drawer consumes means the character orients toward the rectangle the
    /// operator is actually reading.
    #[test]
    fn a_code_subject_is_the_centre_of_the_planned_source_panel() {
        let projection = crate::Projection {
            visual_mode: "code".to_owned(),
            code_view: Some(crate::ProjectionCodeView {
                path: "src/main.rs".to_owned(),
                ..crate::ProjectionCodeView::default()
            }),
            ..crate::Projection::default()
        };
        let layout = crate::render::oi::layout::SceneLayout {
            header: athena_terminal::PixelRect {
                x: 0.0,
                y: 0.0,
                width: 384.0,
                height: 12.0,
            },
            telemetry: athena_terminal::PixelRect {
                x: 0.0,
                y: 12.0,
                width: 100.0,
                height: 200.0,
            },
            world: athena_terminal::PixelRect {
                x: 120.0,
                y: 12.0,
                width: 250.0,
                height: 200.0,
            },
            stage: athena_terminal::PixelRect {
                x: 120.0,
                y: 12.0,
                width: 250.0,
                height: 200.0,
            },
            safe_right: 370.0,
        };
        let safe = crate::render::oi::layout::scene_safe_area(0);
        let plan = crate::render::oi::surface_plan::surface_plan(&projection, &layout, safe);
        assert!(
            plan.has_primary,
            "code with a path must plan a primary surface"
        );
        let clock = crate::render::timeline::PresentationClock::resolve(&projection, 1.0, true);
        let beat = choreograph(&projection, &clock, &plan);
        let subject = beat
            .subject
            .expect("code with a path and a planned surface must name a subject");
        let expected_x = plan.primary.x + plan.primary.width / 2.0;
        let expected_y = plan.primary.y + plan.primary.height / 2.0;
        assert!(
            (subject.0 - expected_x).abs() < 1.0 && (subject.1 - expected_y).abs() < 1.0,
            "subject {subject:?} is not the planned panel centre ({expected_x}, {expected_y})"
        );
        // It is a real scene coordinate, not an entity index: the panel
        // centre must lie inside the stage.
        let sx = subject.0;
        assert!(
            sx >= layout.stage.x && sx <= layout.stage.right(),
            "subject x {sx} lies outside the stage"
        );
    }

    /// Without a primary surface there is no subject, and the character keeps
    /// its facing rather than turning toward invented geometry.
    #[test]
    fn no_planned_surface_means_no_subject() {
        let projection = crate::Projection {
            visual_mode: "code".to_owned(),
            // No code view → has_primary is false.
            ..crate::Projection::default()
        };
        let layout = crate::render::oi::layout::SceneLayout {
            header: athena_terminal::PixelRect {
                x: 0.0,
                y: 0.0,
                width: 384.0,
                height: 12.0,
            },
            telemetry: athena_terminal::PixelRect {
                x: 0.0,
                y: 12.0,
                width: 100.0,
                height: 200.0,
            },
            world: athena_terminal::PixelRect {
                x: 120.0,
                y: 12.0,
                width: 250.0,
                height: 200.0,
            },
            stage: athena_terminal::PixelRect {
                x: 120.0,
                y: 12.0,
                width: 250.0,
                height: 200.0,
            },
            safe_right: 370.0,
        };
        let safe = crate::render::oi::layout::scene_safe_area(0);
        let plan = crate::render::oi::surface_plan::surface_plan(&projection, &layout, safe);
        let clock = crate::render::timeline::PresentationClock::resolve(&projection, 1.0, true);
        let beat = choreograph(&projection, &clock, &plan);
        assert!(
            beat.subject.is_none(),
            "no primary surface must produce no subject"
        );
    }
}
