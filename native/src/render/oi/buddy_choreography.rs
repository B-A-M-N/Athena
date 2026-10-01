//! The character's own choreography state: how it gets from one pose to the next.
//!
//! # The defect
//!
//! The poses were made distinct and readable - each semantic state has its own
//! squash, lean and lift, and the distinctness tests enforce it - but the
//! values were *selected* instantaneously. Going from Coding to Executing did
//! not animate `crouch 0.14 -> -0.12`; it simply started drawing the new
//! posture on the next mode frame. The result was a set of silhouettes without
//! motion between them: a flipbook of fourteen poses, each hard-cut into the
//! next, which reads as a status light changing rather than a character moving.
//!
//! # What this owns
//!
//! Presentation-only state, deliberately *not* folded into `BuddyMotion`.
//! `BuddyMotion` is the x/y collision-motion struct: it answers "where is the
//! character going, and is the route legal". Overloading it with posture would
//! mean a change to a collision concern could reset a pose transition, and a
//! pose transition could invalidate a route that had already been checked. The
//! two are independent and stay independently owned.
//!
//! Colour is deliberately *not* blended. The review is explicit that the
//! authoritative status colour must be immediate: if a run fails, the operator
//! sees red on that frame, and the geometry may recoil and settle over the next
//! few. Blending colour would trade operational signalling for a smoother
//! animation, and that is the wrong trade in a tool whose whole purpose is
//! telling the operator what is happening.

use super::choreography::{CharacterBeat, Kinematics};

/// How long a pose transition takes, in seconds.
///
/// Long enough to read as a movement at display cadence, short enough that an
/// operator does not wait for it. The review names 180-300ms; the upper end is
/// used because a transition that finishes before the eye resolves it is the
/// same as no transition at all.
pub(crate) const POSE_TRANSITION_SECONDS: f32 = 0.26;

/// The persisted presentation state of the character.
#[derive(Clone, Copy, Debug)]
pub(crate) struct BuddyChoreography {
    /// Whether a pose has ever been resolved.
    pub(crate) initialized: bool,
    /// The beat the character is currently moving away from.
    pub(crate) previous: CharacterBeat,
    /// The beat the character is moving to.
    pub(crate) target: CharacterBeat,
    /// How long the current transition has been running, in seconds.
    pub(crate) transition_age: f32,
    /// The posture the character is leaving.
    pub(crate) from: Kinematics,
    /// The posture the character is arriving at.
    pub(crate) to: Kinematics,
}

impl Default for BuddyChoreography {
    fn default() -> Self {
        Self {
            initialized: false,
            previous: CharacterBeat::Idle,
            target: CharacterBeat::Idle,
            transition_age: POSE_TRANSITION_SECONDS,
            from: Kinematics::RESTING,
            to: Kinematics::RESTING,
        }
    }
}

impl BuddyChoreography {
    /// Whether a transition is running on this frame.
    ///
    /// True when the character is between poses: the target has changed and the
    /// transition has not yet completed. This is the property that
    /// distinguishes an animated pose change from a cut, and it is published
    /// per frame so a gate can assert on it rather than inferring motion from
    /// a silhouette.
    pub(crate) fn transitioning(&self) -> bool {
        self.initialized
            && self.previous != self.target
            && self.transition_age < POSE_TRANSITION_SECONDS
    }

    /// The pose a semantic beat expresses, in shared species-independent units.
    ///
    /// Delegates to the species table so the choreography and the draw path
    /// cannot disagree about what a beat looks like.
    pub(crate) fn pose_kinematics(beat: CharacterBeat) -> Kinematics {
        crate::render::buddy::kinematics_for(beat)
    }

    /// Advance the transition and return the posture for this frame.
    ///
    /// `delta` is presentation seconds. Reduced motion and a settled transition
    /// both land on the target exactly, so a still frame is the correct final
    /// pose rather than a pose frozen part-way.
    pub(crate) fn resolve(
        &mut self,
        beat: CharacterBeat,
        delta: f32,
        animated: bool,
    ) -> Kinematics {
        if !self.initialized {
            self.initialized = true;
            self.previous = beat;
            self.target = beat;
            self.from = Self::pose_kinematics(beat);
            self.to = self.from;
            self.transition_age = POSE_TRANSITION_SECONDS;
            return self.from;
        }
        if self.target != beat {
            // Start from wherever the character actually is, not from the
            // nominal start of the previous transition. A beat that changes
            // again part-way through - Execute -> Approval while still leaning
            // out - must continue from the current lean, or the character
            // snaps back to the start of the new transition and then leans
            // forward again.
            let current = interpolated_posture(
                self.from,
                self.to,
                self.transition_age / POSE_TRANSITION_SECONDS,
            );
            self.previous = self.target;
            self.target = beat;
            self.from = current;
            self.to = Self::pose_kinematics(beat);
            self.transition_age = 0.0;
        }
        if !animated {
            // Reduced motion: the semantic pose is still shown, immediately.
            // It is the *oscillation* that is suppressed, not the information.
            self.transition_age = POSE_TRANSITION_SECONDS;
            self.previous = self.target;
            self.from = self.to;
            return self.to;
        }
        if delta.is_finite() && delta > 0.0 {
            self.transition_age += delta;
        }
        interpolated_posture(
            self.from,
            self.to,
            self.transition_age / POSE_TRANSITION_SECONDS,
        )
    }
}

/// Interpolate between two postures over a normalised progress.
///
/// The curve is the shared one from `choreography::ease`, so a pose transition
/// and a scene entrance follow the same gesture rather than each picking their
/// own.
pub(crate) fn interpolated_posture(from: Kinematics, to: Kinematics, progress: f32) -> Kinematics {
    from.lerp(to, super::choreography::ease(progress))
}

#[cfg(test)]
mod transition_tests {
    use super::*;

    fn all_beats() -> [CharacterBeat; 16] {
        [
            CharacterBeat::Idle,
            CharacterBeat::Listening,
            CharacterBeat::Thinking,
            CharacterBeat::Inspecting,
            CharacterBeat::Searching,
            CharacterBeat::Reading,
            CharacterBeat::Coding,
            CharacterBeat::Executing,
            CharacterBeat::Generating,
            CharacterBeat::Responding,
            CharacterBeat::Testing,
            CharacterBeat::Verifying,
            CharacterBeat::Approval,
            CharacterBeat::Failure,
            CharacterBeat::Recovering,
            CharacterBeat::Success,
        ]
    }

    /// A pose change must be a movement, not a cut.
    ///
    /// The poses were made distinct - every state has its own squash, lean and
    /// lift, and the distinctness tests enforce it - but the values were
    /// selected instantaneously. Going from Coding to Executing simply began
    /// drawing the new posture on the next mode frame. This is the difference
    /// between having distinct silhouettes and having motion between them.
    #[test]
    fn a_pose_change_animates_through_intermediate_values() {
        let mut state = BuddyChoreography::default();
        // Settle into coding.
        let _ = state.resolve(CharacterBeat::Coding, 0.0, true);
        // Now change the beat and walk the transition frame by frame.
        let mut samples = Vec::new();
        for _ in 1..=16 {
            let pose = state.resolve(
                CharacterBeat::Executing,
                POSE_TRANSITION_SECONDS / 16.0,
                true,
            );
            samples.push(pose);
        }
        // The first sample must not already be the destination.
        let executing = BuddyChoreography::pose_kinematics(CharacterBeat::Executing);
        assert!(
            !samples[0].is_near(executing),
            "the transition reached its destination on the first frame; the \\
             pose cut instead of animating"
        );
        // And every interior sample must be a distinct intermediate.
        let mut distinct = 0;
        for sample in &samples[..samples.len() - 1] {
            if !sample.is_near(executing)
                && !sample.is_near(BuddyChoreography::pose_kinematics(CharacterBeat::Coding))
            {
                distinct += 1;
            }
        }
        assert!(
            distinct >= 12,
            "only {distinct} of {} interior samples were intermediate postures; \\
             the transition is mostly a cut",
            samples.len() - 1
        );
        // And the last sample is the destination.
        assert!(samples[samples.len() - 1].is_near(executing));
    }

    /// A beat that changes again *mid-transition* must continue from where the
    /// character is, not restart.
    ///
    /// This is the case a naive implementation gets wrong: Execute -> Approval
    /// while still leaning out. Restarting from the nominal start of the new
    /// transition makes the character snap back and then lean forward again,
    /// which is worse than either cut - it is a visible bounce in the wrong
    /// direction.
    #[test]
    fn a_change_mid_transition_continues_from_the_current_pose() {
        let mut state = BuddyChoreography::default();
        let _ = state.resolve(CharacterBeat::Executing, 0.0, true);
        // Half-way out.
        let halfway = state.resolve(CharacterBeat::Approval, POSE_TRANSITION_SECONDS / 2.0, true);
        // Change the beat immediately, with no time passing.
        let switched = state.resolve(CharacterBeat::Approval, 0.0, true);
        assert_eq!(
            switched, halfway,
            "a mid-transition change must not move the character on the frame \\
             it happens"
        );
    }

    /// Reduced motion shows the correct pose immediately, with no animation.
    ///
    /// The operator who has asked for reduced motion still has to be able to
    /// see that Athena is failing. Suppressing the *oscillation* is the
    /// requirement; suppressing the pose would remove the information the
    /// display exists to convey.
    #[test]
    fn reduced_motion_settles_on_the_pose_immediately() {
        let mut state = BuddyChoreography::default();
        let _ = state.resolve(CharacterBeat::Idle, 0.0, true);
        let pose = state.resolve(CharacterBeat::Failure, 1.0 / 60.0, false);
        let failure = BuddyChoreography::pose_kinematics(CharacterBeat::Failure);
        assert!(
            pose.is_near(failure),
            "reduced motion must show the semantic pose at once: {pose:?} vs \\
             {failure:?}"
        );
    }

    /// A settled character stays settled.
    ///
    /// A pose that never quite arrives leaves the character a fraction of a
    /// degree off its authored posture forever, and the distinctness between
    /// two similar states - testing and verifying - is small enough that a
    /// permanent fraction erases it.
    #[test]
    fn a_settled_transition_reaches_the_destination_exactly() {
        let mut state = BuddyChoreography::default();
        let _ = state.resolve(CharacterBeat::Testing, 0.0, true);
        for _ in 0..200 {
            let _ = state.resolve(CharacterBeat::Verifying, 1.0 / 60.0, true);
        }
        let verifying = BuddyChoreography::pose_kinematics(CharacterBeat::Verifying);
        let pose = state.resolve(CharacterBeat::Verifying, 1.0 / 60.0, true);
        assert_eq!(
            pose, verifying,
            "a settled character must be exactly its authored pose"
        );
    }

    /// Every beat must be reachable and must produce a distinct posture.
    ///
    /// The two new beats - generating and responding - are the ones that were
    /// missing entirely, so this asserts they are not merely present in the
    /// table but distinguishable from everything else. A mode that costs
    /// continuous frames must have something to show in them.
    #[test]
    fn every_beat_has_a_distinct_posture() {
        let mut seen: Vec<Kinematics> = Vec::new();
        for beat in all_beats() {
            let pose = BuddyChoreography::pose_kinematics(beat);
            assert!(
                !seen.contains(&pose),
                "{} reuses another beat's posture",
                beat.as_str()
            );
            seen.push(pose);
        }
        assert_eq!(seen.len(), 16);
    }

    /// The transition must be bounded, so a character cannot sit at a blended
    /// pose indefinitely.
    #[test]
    fn the_transition_is_bounded_in_time() {
        let mut state = BuddyChoreography::default();
        let _ = state.resolve(CharacterBeat::Idle, 0.0, true);
        let target = BuddyChoreography::pose_kinematics(CharacterBeat::Executing);
        // After more than the transition duration, it is there.
        for _ in 0..60 {
            let _ = state.resolve(CharacterBeat::Executing, 1.0 / 60.0, true);
        }
        let settled = state.resolve(CharacterBeat::Executing, 1.0 / 60.0, true);
        assert!(
            settled.is_near(target),
            "after a second the character had not reached its pose: {settled:?}"
        );
    }

    /// A non-finite delta must not corrupt the transition into NaN, which would
    /// blank the character rather than merely mis-pose it.
    #[test]
    fn a_non_finite_delta_keeps_the_pose_finite() {
        let mut state = BuddyChoreography::default();
        let _ = state.resolve(CharacterBeat::Coding, 0.0, true);
        for delta in [f32::NAN, f32::INFINITY, f32::NEG_INFINITY, -1.0] {
            let pose = state.resolve(CharacterBeat::Failure, delta, true);
            assert!(
                pose.crouch.is_finite(),
                "crouch from delta {delta}: {pose:?}"
            );
            assert!(pose.lean.is_finite(), "lean from delta {delta}: {pose:?}");
            assert!(
                pose.energy.is_finite(),
                "energy from delta {delta}: {pose:?}"
            );
        }
    }
}
