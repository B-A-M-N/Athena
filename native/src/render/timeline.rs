//! One presentation timeline, with an explicit meaning for every input.
//!
//! # The defect this replaces
//!
//! The frame loop passed two different notions of time into the same rendered
//! frame. The character's whole-body position followed monotonic
//! `motion_time = presentation_time`. Everything else - the caret, the scan
//! sweep, the packets, the star shimmer, the CRT flicker - followed
//! `effect_phase = projection.animation_phase(presentation_time)`.
//!
//! `AnimationState::channel` then gave that single `phase` argument a
//! *different meaning depending on the visual mode*: code got a `code_reveal`
//! that ramps to 1.0 and stops, execute got an `activity_phase` that wraps,
//! read got a `cursor_phase`, search a `scan_phase`, and test/verify fell
//! through to raw `elapsed`. And `frame_animation_key` deliberately treats Code,
//! Execute, Test and Verify as one `VisualFamily::Work`, so the animation state
//! is *not* reset between them.
//!
//! The consequence is a visible discontinuity that no still frame can show. A
//! scene can jump from a nearly complete code reveal (0.98) straight to a
//! wrapping activity phase (0.31) and then to raw elapsed (4.80) as the mode
//! changes, while the character's position stays perfectly smooth because it is
//! following a different clock. The body and the world stutter together for a
//! frame or two at every mode change - which is exactly at the moments the
//! operator is watching to see whether the system responded.
//!
//! # The rule
//!
//! Every animated input has a name, a unit and a reset rule. Nothing is
//! multiplexed on one argument whose meaning changes with the mode. Effects
//! ask for the clock they need by name:
//!
//! | input | unit | resets when |
//! |---|---|---|
//! | `continuous` | seconds | never |
//! | `family_age` | seconds | the visual *family* changes |
//! | `mode_age` | seconds | the visual *mode* changes |
//! | `event_age` | seconds | the *event* changes |
//! | `entrance` | 0..1, one-shot | the mode changes |
//! | `looping(rate)` | 0..1, cycling | never |
//!
//! `entrance` is the one that matters most for the scenes: a gate that fills, a
//! recoil, a completion seal are *one-shots*, and a one-shot on a looping clock
//! either never finishes or restarts at random. The previous success scene
//! computed a phase-based pulse against `effect_phase` in a mode that
//! `is_animated` reported as `false`, so `AnimationState` reset on entering
//! Success and the clock was never advanced: the pulse was frozen at its
//! initial value, and the completion never visibly happened.

use crate::{Projection, VisualMode};

/// How long a mode's entrance one-shot runs, in seconds.
///
/// A pose transition, a gate filling, a failure recoil, a success seal. Long
/// enough to read as a movement, short enough that a frame loop can stop
/// asking for frames once it has settled instead of rendering an idle loop
/// forever.
pub(crate) const ENTRANCE_SECONDS: f32 = 0.70;

/// The presentation timeline for one frame.
///
/// Cheap to copy, and derived rather than stored: the caller owns the clocks and
/// this is the resolved view of them. A struct is used rather than a bag of
/// free functions so a renderer cannot accidentally pass the wrong one - the
/// type system carries the unit.
///
/// Several fields are read by the tests rather than the hot path - `family_age`
/// and `mode_age` exist to be *asserted on*, since the property that matters
/// about them is that they reset on exactly one boundary each. They are part of
/// the type's contract, not speculative additions, and the lint is silenced
/// with that reason rather than by deleting a field a gate depends on.
#[derive(Clone, Copy, Debug)]
#[allow(dead_code)]
pub(crate) struct PresentationClock {
    /// Monotonic presentation seconds. Never resets, never wraps.
    ///
    /// This is what physically continuous motion follows: the character's
    /// locomotion, the CRT flicker, the star shimmer. Nothing that should be
    /// smooth is allowed to jump when the projection changes.
    pub(crate) continuous: f32,
    /// Seconds since the visual *family* last changed.
    ///
    /// Family, not mode, because Code -> Execute -> Test -> Verify is one
    /// continuous piece of work. A transition that restarted on every mode
    /// change would make a task that spends four modes in a row look like four
    /// unrelated events, which is the opposite of what the operator is watching.
    pub(crate) family_age: f32,
    /// Seconds since the visual *mode* last changed.
    ///
    /// The entrance clock. A pose transition belongs to the change of mode, so
    /// this is what it measures, and what makes the transition start when the
    /// mode does rather than when the family does.
    pub(crate) mode_age: f32,
    /// Seconds since the *event* last changed.
    ///
    /// The event is the stable identity of what is being done - the operation,
    /// the file, the approval. It changes when Athena begins something new
    /// inside the same family, which is what starts a new reorientation or
    /// reach without restarting the locomotion.
    pub(crate) event_age: f32,
    /// Normalised one-shot entrance progress, in [0, 1].
    ///
    /// Completes after `ENTRANCE_SECONDS` and then stays at 1.0. A scene that
    /// animates a one-shot reads this; a scene that loops derives its own
    /// cycling phase from `continuous`.
    pub(crate) mode_entrance: f32,
    /// A cycling phase for this mode, in [0, 1).
    ///
    /// The replacement for "whatever `channel()` returned for this mode". It
    /// is a looping phase by construction, so a scene that wants a sweep cannot
    /// accidentally be handed a ramp that has already finished.
    pub(crate) mode_loop: f32,
    /// The event identity this clock is currently measuring.
    ///
    /// A stable hash of the event's identity - mode, operation, action, file,
    /// visible approval, verification status. A progress value is not part of
    /// it, so a counter advancing does not restart the episode.
    pub(crate) event: u64,
    /// The mode this clock's `mode_age` is measuring.
    pub(crate) mode: VisualMode,
    /// Whether the frame loop should keep requesting frames.
    ///
    /// Animated modes always; a one-shot mode only while its entrance is still
    /// running. This is what stops a settled approval from rendering a
    /// continuous loop of frames that change nothing.
    pub(crate) wants_frames: bool,
    /// Seconds since the previous presented frame, measured from the real
    /// presentation gap (or the configured fixed step in a deterministic
    /// capture). Choreography advances by this rather than assuming every
    /// frame arrived exactly on cadence, so a compositor stall slows the
    /// character's *time* not its apparent speed.
    pub(crate) delta: f32,
}

impl PresentationClock {
    /// A cycling phase at `rate` cycles per second, derived from the continuous
    /// clock.
    ///
    /// The point of this is that a scene deriving its own looping phase cannot
    /// be handed a ramping or one-shot value by mistake: whatever is passed
    /// here, what comes out is a cycle.
    pub(crate) fn looping(&self, rate: f32) -> f32 {
        if !self.continuous.is_finite() || !rate.is_finite() || rate <= 0.0 {
            return 0.0;
        }
        (self.continuous * rate).rem_euclid(1.0)
    }

    /// The entrance eased, for effects that should decelerate into place.
    ///
    /// The same curve the character's pose transition uses. A scene entrance
    /// that decelerates while the pose snaps - or the reverse - is two halves
    /// of one event moving at different rates, which is the same defect as the
    /// two clocks, in a smaller window.
    pub(crate) fn eased_entrance(&self) -> f32 {
        super::oi::choreography::ease(self.mode_entrance)
    }

    /// Build the clock for this frame.
    ///
    /// `animation` is the projection's family-keyed state, which supplies the
    /// family age; the mode and event ages are derived here, because the
    /// projection's own state is deliberately keyed on the family and knows
    /// nothing about either.
    pub(crate) fn resolve(projection: &Projection, presentation_time: f32, animated: bool) -> Self {
        let mode = VisualMode::from_projection(projection);
        let event = super::oi::choreography::event_id(projection, mode);
        let animation = &projection.animation;
        let continuous = if presentation_time.is_finite() && presentation_time > 0.0 {
            presentation_time
        } else {
            0.0
        };
        // The ages come from the projection's own advanced counters rather than
        // from subtracting wall-clock stamps. The projection only advances them
        // when it is actually presenting frames, so an idle or a settled scene
        // does not accumulate entrance progress it never rendered, and the two
        // clocks cannot drift apart the way an independent stamp would.
        let mode_age = if animation.mode == mode {
            animation.elapsed_since_mode()
        } else {
            0.0
        };
        let event_age = if animation.event == event {
            animation.elapsed_since_event()
        } else {
            0.0
        };
        let mode_entrance = (mode_age / ENTRANCE_SECONDS).clamp(0.0, 1.0);
        let mode_loop = if continuous.is_finite() {
            (continuous * 0.42).rem_euclid(1.0)
        } else {
            0.0
        };
        // A mode whose only animation is an entrance stops asking for frames
        // once the entrance has settled. `is_animated` used to answer this
        // from a hardcoded per-mode elapsed threshold against a clock whose
        // units changed with the mode, which is how Success - non-animated by
        // that rule, yet containing a phase-driven pulse - ended up with its
        // pulse frozen at its initial value forever.
        let wants_frames = animated && (mode.animates_continuously() || mode_entrance < 1.0);
        Self {
            continuous,
            family_age: animation.elapsed,
            mode_age: mode_age.max(0.0),
            event_age: event_age.max(0.0),
            mode_entrance,
            mode_loop,
            event,
            mode,
            wants_frames,
            delta: crate::platform::active_frame_interval().as_secs_f32(),
        }
    }
}

impl VisualMode {
    /// Whether this mode keeps moving after its entrance has settled.
    ///
    /// Idle has nothing to move; Success is a completion seal that happens once
    /// and then holds; Approval and Failure are a gate filling and a recoil, and
    /// a settled decision surface that keeps pulsing reads as a task that is
    /// still progressing. Everything else is ongoing work.
    pub(crate) fn animates_continuously(self) -> bool {
        !matches!(
            self,
            VisualMode::Idle | VisualMode::Success | VisualMode::Approval | VisualMode::Failure
        )
    }
}

#[cfg(test)]
mod clock_semantics_tests {
    use super::*;

    /// Set up a projection whose family episode is already running, so the
    /// tests exercise the clocks rather than the reset path.
    fn running(mode: &str) -> Projection {
        let mut projection = Projection {
            visual_mode: mode.to_owned(),
            semantic_state: mode.to_owned(),
            ..Projection::default()
        };
        let visual = VisualMode::from_projection(&projection);
        projection
            .animation
            .observe(format!("{:?}", visual.family()), 0);
        let event = super::super::oi::choreography::event_id(&projection, visual);
        projection.animation.observe_moment(visual, event);
        projection
    }

    /// The continuous clock must not jump when the mode changes.
    ///
    /// This is the whole defect. Position and the CRT already followed a
    /// monotonic clock, so they were smooth; everything else followed
    /// `AnimationState::channel`, which changes what `phase` *means* with the
    /// mode. Stepping through a family that does not reset the animation state
    /// (Code, Execute, Test, Verify) must therefore leave the continuous clock
    /// perfectly smooth. If any later frame reports a different continuous
    /// time than the one it was given, something is multiplexing a different
    /// clock into it.
    #[test]
    fn the_continuous_clock_never_resets_within_a_family() {
        let mut projection = running("code");
        let mut previous = -1.0_f32;
        for mode in ["code", "execute", "test", "verify", "execute"] {
            projection.visual_mode = mode.to_owned();
            projection.semantic_state = mode.to_owned();
            let visual = VisualMode::from_projection(&projection);
            // The family does not reset: all of these are `Work`.
            projection
                .animation
                .observe(format!("{:?}", visual.family()), 0);
            let event = super::super::oi::choreography::event_id(&projection, visual);
            for frame in 0..600 {
                projection
                    .animation
                    .advance(crate::platform::active_frame_interval().as_secs_f32());
                projection.animation.observe_moment(visual, event);
                let time = frame as f32 / 60.0;
                let clock = PresentationClock::resolve(&projection, time, true);
                assert_eq!(
                    clock.continuous, time,
                    "the continuous clock reported {time} as {} in {mode}; it is \
                     being derived from something other than presentation time",
                    clock.continuous
                );
                assert!(clock.continuous >= 0.0);
                previous = clock.continuous;
            }
        }
        assert_eq!(previous, 599.0 / 60.0, "the last frame was not presented");
    }

    /// The mode age resets on a mode change and not otherwise.
    #[test]
    fn the_mode_age_measures_the_mode() {
        let mut projection = running("execute");
        let execute = VisualMode::Execute;
        // One second of frames, observed the way the frame runtime observes:
        // `observe_moment` runs before the advance, exactly as in
        // `FrameRuntime::draw_if_ready`.
        for _ in 0..60 {
            let event = super::super::oi::choreography::event_id(&projection, execute);
            projection.animation.observe_moment(execute, event);
            projection.animation.advance(1.0 / 60.0);
        }
        let at_one = PresentationClock::resolve(&projection, 1.0, true);
        assert!(
            at_one.mode_age > 0.9,
            "a second of frames must produce a second of mode age, got {}",
            at_one.mode_age
        );
        // Still the same mode: another second of frames keeps counting. The
        // age is the projection's own advanced counter, not a difference of
        // wall-clock stamps, so the frame loop has to actually present them.
        for _ in 0..60 {
            let event = super::super::oi::choreography::event_id(&projection, execute);
            projection.animation.observe_moment(execute, event);
            projection.animation.advance(1.0 / 60.0);
        }
        let later = PresentationClock::resolve(&projection, 2.0, true);
        assert!(
            later.mode_age > at_one.mode_age,
            "the same mode must keep ageing: {} then {}",
            at_one.mode_age,
            later.mode_age
        );

        // A new mode: the entrance restarts, the continuous clock does not.
        projection.visual_mode = "test".to_owned();
        let test = VisualMode::Test;
        projection
            .animation
            .observe(format!("{:?}", test.family()), 1);
        let test_event = super::super::oi::choreography::event_id(&projection, test);
        projection.animation.observe_moment(test, test_event);
        let switched = PresentationClock::resolve(&projection, 5.0, true);
        assert_eq!(
            switched.mode_age, 0.0,
            "a mode change must restart the entrance"
        );
        assert_eq!(
            switched.continuous, 5.0,
            "the continuous clock reset on a mode change"
        );
    }

    /// The event age resets when the *event* changes, and only then.
    ///
    /// This is the missing episode boundary. The family key is deliberately
    /// broad so that Code -> Execute -> Test does not restart the scene's
    /// shared motion; with only that key, nothing ever knew a new operation had
    /// begun inside the same family. The event key supplies the boundary
    /// without disturbing the family or the locomotion.
    #[test]
    fn the_event_age_resets_on_a_new_event_only() {
        let mut projection = running("execute");
        let execute = VisualMode::Execute;
        let first = super::super::oi::choreography::event_id(&projection, execute);
        for _ in 0..120 {
            let event = super::super::oi::choreography::event_id(&projection, execute);
            projection.animation.observe_moment(execute, event);
            projection.animation.advance(1.0 / 60.0);
        }
        let settled = PresentationClock::resolve(&projection, 2.0, true);
        assert!(settled.event_age > 1.9, "event age {}", settled.event_age);

        // Same mode, same family, a different operation: a new event.
        projection.active_operation = Some(crate::ProjectionOperation {
            id: "op-next".to_owned(),
            ..crate::ProjectionOperation::default()
        });
        let next = super::super::oi::choreography::event_id(&projection, execute);
        assert_ne!(next, first, "the fixture must change the event identity");
        projection.animation.observe_moment(execute, next);
        let restarted = PresentationClock::resolve(&projection, 2.0, true);
        assert_eq!(
            restarted.event_age, 0.0,
            "a new event must start a new episode"
        );
        assert!(
            restarted.continuous >= settled.continuous,
            "a new event must not rewind the continuous clock"
        );
        assert!(
            restarted.family_age >= settled.family_age,
            "a new event must not rewind the family clock"
        );
    }

    /// The entrance is a one-shot that completes and holds, and it must
    /// complete inside a bounded window so the frame loop can stop.
    #[test]
    fn the_entrance_completes_and_then_holds() {
        let mut projection = running("success");
        let success = VisualMode::Success;
        let event = super::super::oi::choreography::event_id(&projection, success);
        projection.animation.observe_moment(success, event);
        let start = PresentationClock::resolve(&projection, 0.0, true);
        assert_eq!(start.mode_entrance, 0.0, "a fresh mode must start at zero");
        // Halfway: genuinely mid-entrance, not a step function.
        for _ in 0..21 {
            let event = super::super::oi::choreography::event_id(&projection, success);
            projection.animation.observe_moment(success, event);
            projection.animation.advance(1.0 / 60.0);
        }
        let mid = PresentationClock::resolve(&projection, 0.35, true);
        assert!(
            mid.mode_entrance > 0.2 && mid.mode_entrance < 0.8,
            "halfway through the window the entrance was {}",
            mid.mode_entrance
        );
        // Past the window: completed, and it *stays* completed.
        for _ in 0..60 {
            let event = super::super::oi::choreography::event_id(&projection, success);
            projection.animation.observe_moment(success, event);
            projection.animation.advance(1.0 / 60.0);
        }
        let after = PresentationClock::resolve(&projection, 2.0, true);
        assert_eq!(after.mode_entrance, 1.0);
        let much_later = PresentationClock::resolve(&projection, 60.0, true);
        assert_eq!(
            much_later.mode_entrance, 1.0,
            "the entrance restarted; the success pulse would never complete"
        );
        assert!(
            !much_later.wants_frames,
            "a settled one-shot must stop asking for frames"
        );
    }

    /// A looping phase derived from the clock must be a cycle, whatever was
    /// passed in.
    #[test]
    fn a_derived_loop_is_always_a_cycle() {
        let projection = running("execute");
        let clock = PresentationClock::resolve(&projection, 12.345, true);
        for rate in [0.0_f32, -1.0, 0.35, 0.9, 1.7, f32::NAN, f32::INFINITY] {
            let phase = clock.looping(rate);
            assert!(phase.is_finite(), "looping({rate}) was {phase}");
            assert!((0.0..1.0).contains(&phase), "looping({rate}) = {phase}");
        }
    }

    /// The entrance must be slow at both ends, or a pose transition reads as a
    /// snap followed by a drift.
    ///
    /// This is the same curve the character's own transition uses, and it is
    /// asserted here because a scene entrance and a pose change are two halves
    /// of one event: if they move at different rates the operator sees a scene
    /// that has finished arriving while the character is still moving, or the
    /// reverse.
    #[test]
    fn the_entrance_ease_is_slow_at_both_ends() {
        let mut projection = running("execute");
        let execute = VisualMode::Execute;
        // Sample before the first advance, which is what the renderer sees on
        // the frame the mode is entered: the entrance is at zero, not one
        // frame in.
        let mut eased = vec![PresentationClock::resolve(&projection, 0.0, true).eased_entrance()];
        // Sample exactly the entrance window. Past it the curve is saturated at
        // 1.0, so a window that overshoots would compare a moving edge against a
        // flat one and report a symmetry failure that is not there.
        const SAMPLES: usize = 120;
        for _ in 0..SAMPLES {
            let event = super::super::oi::choreography::event_id(&projection, execute);
            projection.animation.observe_moment(execute, event);
            projection
                .animation
                .advance(ENTRANCE_SECONDS / SAMPLES as f32);
            eased.push(PresentationClock::resolve(&projection, 0.0, true).eased_entrance());
        }
        assert_eq!(eased[0], 0.0, "a fresh mode must start at zero");
        assert!(
            (eased[eased.len() - 1] - 1.0).abs() < 1e-4,
            "the window did not complete the entrance, it reached {}",
            eased[eased.len() - 1]
        );
        // The first tenth of the window covers a small fraction of the whole.
        let tenth = (eased.len() / 10).max(1);
        assert!(
            eased[tenth] < 0.08,
            "the entrance is already {} of the way out one tenth in",
            eased[tenth]
        );
        // And the last tenth adds no more than the first, by symmetry.
        let early = eased[tenth] - eased[0];
        let late = eased[eased.len() - 1] - eased[eased.len() - 1 - tenth];
        assert!(
            (late - early).abs() < 0.01,
            "the entrance ease is not symmetric: {early:.4} out, {late:.4} in"
        );
        // Monotone throughout: an overshoot would settle backwards.
        for window in eased.windows(2) {
            assert!(
                window[1] >= window[0] - 1e-6,
                "the entrance overshot and came back: {window:?}"
            );
        }
    }

    /// Success must actually animate while its entrance runs.
    ///
    /// `VisualMode::is_animated` reported `false` for Success outright, while
    /// `draw_success_scene` contained a phase-based pulse. `AnimationState` was
    /// reset on entering Success and then never advanced, because nothing asked
    /// for frames, so the pulse was frozen at its initial value for as long as
    /// the mode was on screen. The completion - the single most important thing
    /// the scene has to show - never visibly happened.
    #[test]
    fn success_animates_for_its_entrance_and_then_stops() {
        let mut projection = running("success");
        let success = VisualMode::Success;
        let event = super::super::oi::choreography::event_id(&projection, success);
        projection.animation.observe_moment(success, event);
        assert!(
            success.is_animated(&projection),
            "success must animate while its completion is playing"
        );
        // Past the entrance it stops, and the scene must be able to hold.
        for _ in 0..120 {
            let event = super::super::oi::choreography::event_id(&projection, success);
            projection.animation.observe_moment(success, event);
            projection.animation.advance(1.0 / 60.0);
        }
        assert!(
            !success.is_animated(&projection),
            "a settled success must stop rendering frames it does not need"
        );
    }

    /// A one-shot mode that begins late in an ongoing family must still play
    /// its whole entrance.
    ///
    /// The old rule compared the *family's* elapsed against a per-mode
    /// constant. A task that had been executing for ten seconds and then
    /// entered approval was declared unanimated on its first frame, so the
    /// gate never visibly filled.
    #[test]
    fn a_one_shot_mode_entered_late_still_plays_its_entrance() {
        let mut projection = running("execute");
        for _ in 0..600 {
            projection.animation.advance(1.0 / 60.0);
        }
        assert!(
            projection.animation.elapsed > 9.0,
            "the fixture must have a long family history"
        );
        let approval = VisualMode::Approval;
        projection.visual_mode = "approval".to_owned();
        projection
            .animation
            .observe(format!("{:?}", approval.family()), 1);
        let event = super::super::oi::choreography::event_id(&projection, approval);
        projection.animation.observe_moment(approval, event);
        assert_eq!(projection.animation.elapsed_since_mode(), 0.0);
        assert!(
            approval.is_animated(&projection),
            "an approval entered after ten seconds of execution must still fill \
             its gate; the family clock said it was already old"
        );
    }
}
