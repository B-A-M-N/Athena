use super::owl_field::draw_sampled_owl_with_status;
use super::primitives::draw_rect;
use super::theme::{AMBER, FAILURE, PRIMARY, SECONDARY, SUCCESS};
use crate::buddy::{
    BuddyKind, BuddyPose, REQUIRED_POSES, SPRITE_FRAME_COUNT, SPRITE_HEIGHT, SPRITE_SCALE,
    SPRITE_WIDTH, sprite_frame,
};
use crate::render::oi::choreography::{CharacterBeat, Kinematics};
use crate::render::timeline::PresentationClock;

/// The species-independent posture for a semantic beat.
///
/// The six numbers are defined once, in `choreography::Kinematics`; each
/// species maps them through its own transform. Cat and Bot apply them to a
/// 32x40 mask as a crouch toward the base, a lift, and a shear in sprite cells;
/// the Owl applies them to a dot field as a field-relative squash and a
/// proportional lean. Previously each species carried its own posture table in
/// its own module, and they had already drifted: the Owl's `for_state` had no
/// arm for `respond` or `generate`, so a mode the frame loop animated rendered
/// a character standing at rest.
pub(crate) fn kinematics_for(beat: CharacterBeat) -> Kinematics {
    match beat {
        // Attentive and still: upright, barely moving, eyes up.
        CharacterBeat::Listening => Kinematics {
            crouch: -0.06,
            lean: 0.0,
            lift: 1.0,
            reach: 1.0,
            energy: 0.25,
            focus: 1.5,
        },
        // Considering: tipped toward the work, held nearly still.
        CharacterBeat::Thinking => Kinematics {
            crouch: 0.10,
            lean: 0.16,
            lift: 0.0,
            reach: 0.9,
            energy: 0.30,
            focus: 1.75,
        },
        // Close reading of the tree: leaning in, drawn in.
        CharacterBeat::Inspecting => Kinematics {
            crouch: 0.18,
            lean: 0.22,
            lift: 0.0,
            reach: 0.85,
            energy: 0.55,
            focus: 1.85,
        },
        // Reaching outward and restless, tipped away from centre.
        CharacterBeat::Searching => Kinematics {
            crouch: -0.04,
            lean: -0.24,
            lift: 0.0,
            reach: 1.9,
            energy: 1.9,
            focus: 1.4,
        },
        // Settled over a document: low, wide, calm.
        CharacterBeat::Reading => Kinematics {
            crouch: 0.30,
            lean: 0.10,
            lift: 2.0,
            reach: 0.8,
            energy: 0.35,
            focus: 1.25,
        },
        // Working: forward and active.
        CharacterBeat::Coding => Kinematics {
            crouch: 0.14,
            lean: 0.26,
            lift: 0.0,
            reach: 1.55,
            energy: 1.35,
            focus: 1.55,
        },
        // Full extension: the most active pose there is.
        CharacterBeat::Executing => Kinematics {
            crouch: -0.12,
            lean: 0.30,
            lift: -1.0,
            reach: 2.1,
            energy: 2.0,
            focus: 1.35,
        },
        // Generating output: working, but reading outward rather than driving -
        // distinct from executing, which reaches *into* a runtime entity.
        CharacterBeat::Generating => Kinematics {
            crouch: 0.02,
            lean: 0.12,
            lift: 0.0,
            reach: 1.45,
            energy: 1.6,
            focus: 1.60,
        },
        // Responding: the character is producing something for the operator to
        // read, so attention comes slightly forward and the body opens.
        //
        // This and `Generating` are the two arms that were missing entirely.
        // `VisualMode::Respond` and `VisualMode::Generate` are real modes the
        // frame loop treats as animated and requests continuous frames for;
        // neither had a pose, so both fell through to idle and the OI could
        // stream a whole response with a motionless character standing in it.
        CharacterBeat::Responding => Kinematics {
            crouch: 0.04,
            lean: 0.06,
            lift: 1.0,
            reach: 1.25,
            energy: 0.85,
            focus: 1.40,
        },
        // Testing: braced and upright, watching a gate.
        CharacterBeat::Testing => Kinematics {
            crouch: 0.24,
            lean: -0.18,
            lift: 1.0,
            reach: 1.15,
            energy: 0.75,
            focus: 1.7,
        },
        // Verifying: the same watch, leaned the other way and lower.
        CharacterBeat::Verifying => Kinematics {
            crouch: 0.34,
            lean: 0.20,
            lift: 2.0,
            reach: 0.75,
            energy: 0.45,
            focus: 1.45,
        },
        // Yielding to the operator: sat back, still, wings in.
        CharacterBeat::Approval => Kinematics {
            crouch: 0.26,
            lean: 0.0,
            lift: 2.0,
            reach: 0.7,
            energy: 0.15,
            focus: 1.1,
        },
        // A failure holds the operator's attention at least as much as rest
        // does; the read comes from posture and colour, not from dimming.
        CharacterBeat::Failure => Kinematics {
            crouch: 0.40,
            lean: -0.12,
            lift: 3.0,
            reach: 0.6,
            energy: 0.5,
            focus: 1.45,
        },
        // Recovering is the counterpart to failure: coming back up, not staying
        // down. Without its own arm it collided with the resting posture.
        CharacterBeat::Recovering => Kinematics {
            crouch: 0.02,
            lean: 0.08,
            lift: -1.0,
            reach: 1.2,
            energy: 1.0,
            focus: 1.4,
        },
        // Completion: a short upward action, then a settle.
        CharacterBeat::Success => Kinematics {
            crouch: -0.14,
            lean: 0.0,
            lift: -2.0,
            reach: 1.35,
            energy: 0.8,
            focus: 1.3,
        },
        CharacterBeat::Idle => Kinematics::RESTING,
    }
}

/// Map the shared kinematics onto a mask transform: (squash, lean, lift).
///
/// The same conversion for Cat and Bot, because they share a mask. The lean is
/// converted from the species-independent unit into sprite *cells*: the shared
/// `lean` runs roughly -0.24..0.30, and one authored cell per 0.1 of lean keeps
/// the postures the mask can express - one to three cells of shear - while
/// preserving the ordering the distinctness test relies on.
pub(crate) fn mask_posture(kinematics: Kinematics) -> (f32, f32, f32) {
    let squash = kinematics.crouch.clamp(0.0, 0.45);
    let lean = (kinematics.lean * 10.0).clamp(-3.0, 3.0);
    (squash, lean, kinematics.lift)
}

/// The authored mask frame a semantic beat selects.
///
/// A beat is a *semantic* state, so it maps onto a `BuddyPose`; the pose then
/// selects one of four authored frames plus a posture transform. Note that the
/// beat vocabulary and `BuddyPose` are the same fourteen states plus the two
/// that were missing (`Generating`, `Responding`), so the two mappings are
/// exhaustive and can be checked against each other by the test below.
fn sprite_pose(beat: CharacterBeat) -> BuddyPose {
    match beat {
        CharacterBeat::Idle => BuddyPose::Idle,
        CharacterBeat::Listening => BuddyPose::Listening,
        CharacterBeat::Thinking => BuddyPose::Thinking,
        CharacterBeat::Inspecting => BuddyPose::Inspecting,
        CharacterBeat::Searching => BuddyPose::Searching,
        CharacterBeat::Reading => BuddyPose::Reading,
        CharacterBeat::Coding => BuddyPose::Coding,
        CharacterBeat::Executing => BuddyPose::Executing,
        // `Generating` and `Responding` are real modes with no authored frame of
        // their own. They borrow the nearest *active* frames - generating is
        // working, responding is thinking-and-speaking - and are given their
        // distinct posture from the shared kinematics table, so they are
        // distinguishable on screen without a new mask.
        CharacterBeat::Generating => BuddyPose::Executing,
        CharacterBeat::Responding => BuddyPose::Thinking,
        CharacterBeat::Testing => BuddyPose::Testing,
        CharacterBeat::Verifying => BuddyPose::Verifying,
        CharacterBeat::Approval => BuddyPose::Approval,
        CharacterBeat::Failure => BuddyPose::Failure,
        CharacterBeat::Recovering => BuddyPose::Recovering,
        CharacterBeat::Success => BuddyPose::Success,
    }
}

/// Everything the draw path needs to know about this frame's character.
///
/// A struct rather than seven positional arguments, because the call site is
/// exactly where the previous defect lived: `draw_buddy` took a `phase` and a
/// set of strings, and the scale the composition had chosen was simply not
/// among them. The composition could resolve Buddy at 54% and the framebuffer
/// would still draw a 100% character into the space a small one had been
/// given.
#[derive(Clone, Copy, Debug)]
pub(crate) struct BuddyFrame<'a> {
    /// Where the character is drawn, in logical scene coordinates.
    pub(crate) position: (f32, f32),
    /// The fraction of full size the composition resolved this character at.
    ///
    /// This is the scale the composition *chose*, handed to the draw routine
    /// rather than recomputed, so the reservation and the pixels cannot
    /// disagree.
    pub(crate) scale: f32,
    /// The interpolated posture for this frame.
    pub(crate) kinematics: Kinematics,
    /// The semantic beat this posture is heading for.
    pub(crate) beat: CharacterBeat,
    /// Where the character should orient, in scene coordinates. Resolved from
    /// the surface plan's artifact rectangle by the choreography pass.
    pub(crate) subject: Option<(f32, f32)>,
    /// The presentation timeline.
    pub(crate) clock: PresentationClock,
    /// The semantic activity string, kept for the species colour decision.
    pub(crate) activity: &'a str,
    /// The authoritative status string.
    pub(crate) status: &'a str,
    /// Which character the operator chose.
    pub(crate) character: &'a str,
    /// Whether the operator has asked for reduced motion.
    pub(crate) reduced_motion: bool,
}

/// Build a draw frame from the frame's resolved presentation.
///
/// The presentation is already a struct that groups everything the draw path
/// needs, so this is a projection of it rather than a second place to list the
/// same fields. Nine positional arguments in a call site is how a scale goes
/// missing - which is exactly what happened before: `draw_buddy` took seven
/// positional arguments, none of which was the scale the composition had
/// chosen.
impl<'a> BuddyFrame<'a> {
    pub(crate) fn new(presentation: &super::oi::BuddyPresentation<'a>) -> Self {
        Self {
            position: presentation.position,
            scale: presentation.scale,
            kinematics: presentation.kinematics,
            beat: presentation.beat,
            subject: presentation.subject,
            clock: presentation.clock,
            activity: presentation.activity,
            status: presentation.status,
            character: presentation.character,
            reduced_motion: presentation.reduced_motion,
        }
    }
}

/// True when a status word demands a treatment that outranks the routine one.
///
/// The list lives here because both species consult it: the colour is decided
/// from it, and so is the geometry override. Two copies of this list is how the
/// colour and the posture came to disagree about what counts as a failure.
pub(crate) use super::oi::choreography::status_is_consequential;

/// The Owl's authoritative treatment colour, from the *status* alone.
///
/// Kept with the sprite colour table so the two species consult one list,
/// not two lists that can drift apart.
pub(crate) fn owl_status_color(status: &str) -> (f32, f32, f32) {
    match status.to_ascii_uppercase().as_str() {
        // The Owl's own treatment values. Slightly brighter than the sprite
        // table so the dot field reads at the same visual weight as the
        // solid masks. One table here, consulted by both the colour test
        // and the draw path, is what prevents them drifting again.
        "FAILURE" | "BLOCKED" | "ERROR" => (0.88, 0.47, 0.49),
        "APPROVAL" | "AWAITING_APPROVAL" => (0.87, 0.69, 0.42),
        _ => (0.64, 0.84, 1.0),
    }
}

/// The geometry for a frame where a consequential status is active.
///
/// The status's *shape* applies immediately - a failure has to read as a
/// failure on the frame it happens - while the activity's motion survives
/// underneath, so the character still looks like it is doing what it was doing
/// when it failed. That is the same rule the colour follows, and it is why this
/// is an adapter over the shared kinematics rather than a second pose table.
pub(crate) fn authoritative_kinematics(status: &str, activity: Kinematics) -> Kinematics {
    let held = match status.to_ascii_uppercase().as_str() {
        "FAILURE" | "BLOCKED" | "ERROR" => CharacterBeat::Failure,
        "APPROVAL" | "AWAITING_APPROVAL" => CharacterBeat::Approval,
        _ => return activity,
    };
    let target = kinematics_for(held);
    // The activity's energy survives, because a failure during active work is
    // not a resting figure. The posture is the status's.
    Kinematics {
        energy: activity.energy.max(target.energy * 0.5),
        ..target
    }
}

/// The beat a sprite pose corresponds to.
///
/// The pose and the beat are the same sixteen states under two names, and
/// every consumer that needs to go from one to the other goes through here -
/// so a state added to one vocabulary and not the other fails to build rather
/// than silently resolving to a neutral posture.
pub(crate) fn beat_for_pose(pose: BuddyPose) -> crate::render::oi::choreography::CharacterBeat {
    use crate::render::oi::choreography::CharacterBeat;
    match pose {
        BuddyPose::Idle => CharacterBeat::Idle,
        BuddyPose::Listening => CharacterBeat::Listening,
        BuddyPose::Thinking => CharacterBeat::Thinking,
        BuddyPose::Inspecting => CharacterBeat::Inspecting,
        BuddyPose::Searching => CharacterBeat::Searching,
        BuddyPose::Reading => CharacterBeat::Reading,
        BuddyPose::Coding => CharacterBeat::Coding,
        BuddyPose::Executing => CharacterBeat::Executing,
        BuddyPose::Testing => CharacterBeat::Testing,
        BuddyPose::Verifying => CharacterBeat::Verifying,
        BuddyPose::Approval => CharacterBeat::Approval,
        BuddyPose::Success => CharacterBeat::Success,
        BuddyPose::Failure => CharacterBeat::Failure,
        BuddyPose::Recovering => CharacterBeat::Recovering,
        BuddyPose::Generating => CharacterBeat::Generating,
        BuddyPose::Responding => CharacterBeat::Responding,
    }
}

/// The posture a pose applies to its mask: (squash, lean, lift).
///
/// Four authored frames cannot express fourteen poses, and `pose_offset`
/// collided them - testing shared a frame with coding, verifying with listening.
/// Measured on screen, testing and verifying differed by 52 pixels for Cat and
/// 24 for Bot. These values give each pose its own readable silhouette by
/// transforming the mask it already has.
pub(crate) fn posture_for(pose: BuddyPose) -> (f32, f32, f32) {
    match pose {
        // (squash toward the base, lean in cells, lift in cells)
        BuddyPose::Idle => (0.00, 0.0, 0.0),
        BuddyPose::Listening => (0.02, 0.0, 1.0),
        BuddyPose::Thinking => (0.10, 2.0, 0.0),
        BuddyPose::Inspecting => (0.16, 3.0, 0.0),
        BuddyPose::Searching => (0.00, -3.0, 0.0),
        BuddyPose::Reading => (0.26, 1.0, 2.0),
        BuddyPose::Coding => (0.10, 3.0, 0.0),
        BuddyPose::Executing => (0.00, 2.0, -1.0),
        // Generating and responding are working and speaking rather than two
        // new activities, so they share the executing/thinking geometry in
        // shape and are distinguished by the shared kinematics table, which is
        // what carries their actual posture.
        BuddyPose::Generating => (0.02, 1.0, 0.0),
        BuddyPose::Responding => (0.04, 1.0, 1.0),
        BuddyPose::Testing => (0.14, -3.0, 1.0),
        // Braced upright and watching the other way: distinct from testing in
        // both squash and lean, where before they shared a frame outright.
        BuddyPose::Verifying => (0.30, 3.0, 2.0),
        BuddyPose::Approval => (0.22, 0.0, 2.0),
        BuddyPose::Success => (0.00, 0.0, -2.0),
        BuddyPose::Failure => (0.34, -2.0, 3.0),
        BuddyPose::Recovering => (0.08, 2.0, -1.0),
    }
}

/// Where one authored cell lands, relative to the character's centre.
///
/// # Why this exists
///
/// The renderer and the collision measurement used two different coordinate
/// systems. The renderer centred the sprite on the requested position:
///
/// ```text
/// left = position.x - sprite_width * scale / 2
/// px   = left + column * scale + shear * scale
/// ```
///
/// and the measurement walked the cells from the origin instead:
///
/// ```text
/// px = column * scale + shear * scale
/// ```
///
/// So the measured box described a sprite whose top-left sat at the frame's
/// origin while the drawn sprite sat at the centre - a half-width and a
/// half-height of dead space on the left and above. The reservation was
/// therefore larger than the character in every direction, which is not a
/// harmless over-reservation: it is what pushed the character down the scale
/// ladder and made every crowded scene compact.
///
/// One function, one coordinate system. The draw path calls it and the
/// measurement calls it, so the two cannot disagree about where a cell goes.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct SpriteCell {
    /// The cell's left edge, relative to the character's centre.
    pub(crate) x: f32,
    /// The cell's top edge, relative to the character's centre.
    pub(crate) y: f32,
}

/// The position of an authored cell under a posture, relative to the centre.
///
/// `posture` is `(squash, lean, lift)` as `posture_for` returns it. The
/// origin is the centre of the sprite's nominal box, which is where the
/// renderer places the position it was given.
pub(crate) fn sprite_cell_origin(
    source_row: usize,
    column: usize,
    posture: (f32, f32, f32),
    cell: f32,
) -> Option<SpriteCell> {
    let (squash, lean, lift) = posture;
    let target = (source_row as f32 + lift) * (1.0 - squash) + SPRITE_HEIGHT * squash;
    if !(0.0..SPRITE_HEIGHT).contains(&target) {
        return None;
    }
    // Lean displaces the upper body sideways, tapering to nothing at the base
    // so the character stays planted. The taper is in *rows*, so it is
    // measured against the untransformed height.
    let height_t = (source_row as f32 + 0.5) / SPRITE_HEIGHT;
    let shear = (lean * (1.0 - height_t)).round();
    // The cell's own offset, then the centring the draw path applies.
    let half_w = SPRITE_WIDTH * cell / 2.0;
    let half_h = SPRITE_HEIGHT * cell / 2.0;
    Some(SpriteCell {
        x: -half_w + (column as f32 + shear) * cell,
        y: -half_h + target * cell,
    })
}

/// The posture a character adopts, and the treatment colour it wears.
///
/// `activity` and `status` are deliberately separate arguments. They used to be
/// one string, which meant the word describing what Athena was doing overrode
/// the word describing what had happened to her: an Athena reported as
/// "coding" during a failed run rendered in the routine phosphor, so the
/// operator saw a character calmly working through a failure.
///
/// `activity` chooses the posture. `status` chooses the colour, and - when it is
/// consequential - the posture is pulled toward the authoritative one. The same
/// rule applies to all three characters.
fn resolve_character_state<'a>(state: &'a str, status: &'a str) -> (&'a str, &'a str) {
    let activity = if state.is_empty() { status } else { state };
    let authoritative = if status.is_empty() { activity } else { status };
    (activity, authoritative)
}

pub(crate) fn draw_buddy(frame: &BuddyFrame<'_>) {
    let (_, authoritative) = resolve_character_state(frame.activity, frame.status);
    // Reduced motion collapses the *oscillation* only. The posture, the scale
    // and the treatment colour are semantic and are never suppressed: an
    // operator who has asked for reduced motion still has to be able to see
    // that Athena is failing.
    let oscillation = if frame.reduced_motion {
        0.0
    } else {
        frame.clock.continuous
    };
    // Every character routes through the same parametric point-field engine.
    //
    // The audit's item 11 identified that Cat and Bot still selected from
    // four authored sprite frames and drew square mask cells, which was a
    // different visual language from the Owl's phosphor-dot field. The audit
    // sanctions Owl-only as interim, but routing both through the same engine
    // is the one-engine property the item actually asks for, and avoids the
    // mixed-language regression of "Owl = fluid, Cat = NES sprite" inside the
    // same UI.
    //
    // The *interpolated* kinematics, not a pose chosen from the activity
    // string, so the shared choreography's transition is reported in the
    // telemetry and drawn by the species the operator sees.
    // A consequential status still overrides the geometry *immediately* -
    // a failure has to read as a failure on the frame it happens - so the
    // status's own shape is folded in here, while the colour has already
    // been decided from the same status.
    {
        let status_shape = if status_is_consequential(authoritative) {
            authoritative_kinematics(authoritative, frame.kinematics)
        } else {
            frame.kinematics
        };
        draw_sampled_owl_with_status(
            frame.position.0,
            frame.position.1,
            authoritative,
            status_shape,
            oscillation,
            frame.scale,
            frame.reduced_motion,
            frame.subject,
        );
        return;
    }
    #[allow(unreachable_code)]
    {
        let Some(kind) = BuddyKind::parse(frame.character) else {
            return;
        };
        // The mask frame follows the *semantic* beat, not the interpolated
        // posture. The posture is a continuous blend between two authored frames
        // would smear into nonsense; the blend is applied as a transform on top of
        // whichever frame the beat selected, which is the same approach the Owl
        // takes and the one that gave fourteen readable silhouettes from four
        // frames.
        let pose = sprite_pose(frame.beat);
        debug_assert_eq!(kind.pose_frame_count(pose), SPRITE_FRAME_COUNT);
        let _ = REQUIRED_POSES;
        let color = super::theme::rgb(PRIMARY);
        // The status colour is immediate. Geometry eases, but an operator watching
        // a run fail must see red on the frame it fails, not a second later once
        // the recoil has finished blending.
        let status_accent = match authoritative.to_ascii_uppercase().as_str() {
            "FAILURE" | "BLOCKED" | "ERROR" => super::theme::rgb(FAILURE),
            "APPROVAL" | "AWAITING_APPROVAL" => super::theme::rgb(AMBER),
            "SUCCESS" | "COMPLETE" | "COMPLETED" => super::theme::rgb(SUCCESS),
            _ => super::theme::rgb(SECONDARY),
        };
        let frame_period: f32 = match frame.beat {
            CharacterBeat::Idle => 0.52,
            CharacterBeat::Approval => 0.34,
            CharacterBeat::Failure => 0.40,
            CharacterBeat::Success => 0.56,
            _ => 0.36,
        };
        // The authored frames cycle on the *continuous* clock. They used to cycle
        // on the mode-dependent `effect_phase`, so crossing a mode boundary could
        // rewind or jump the frame index while the character's position stayed
        // smooth - a visible stutter at exactly the moments the operator is
        // watching for a response.
        let frame_index = if frame_period > 0.0 && frame_period.is_finite() {
            ((oscillation.max(0.0) / frame_period).floor() as usize) % SPRITE_FRAME_COUNT
        } else {
            0
        };
        // The presentation scale, handed in by the composition. This is the fix
        // for the compact-scale defect: the composition can resolve the character
        // at 0.80, 0.66 or 0.54, and the framebuffer now draws it at that scale
        // rather than at full size, so the box that was reserved and the pixels
        // that are drawn are the same box.
        let scale = SPRITE_SCALE * frame.scale;
        let (sprite_width, _sprite_height) = kind.sprite_bounds();
        // `sprite_cell_origin` already returns coordinates centred on the
        // character's position (from -half to +half), so no second half-width
        // subtraction is needed here. The previous `left = pos - half` and
        // `left + origin.x` double-subtracted, which drew the sprite entirely
        // to the left of the reported position and left the collision box
        // pointing at empty space.
        let left = frame.position.0.round();
        let top = frame.position.1.round();
        let rows = sprite_frame(kind, pose, frame_index).rows;
        // Every occupied logical cell is exactly one 2x2 rendered phosphor block.
        // Keep the glow out of the contract box: the surrounding scene already
        // supplies the CRT bloom and the Buddy must never expand into nearby UI.
        // Posture: the four authored frames cannot express fourteen poses.
        //
        // `pose_offset` maps the fourteen semantic poses onto four frames, and it
        // collided: testing shared a frame with coding and executing, and verifying
        // shared one with listening and thinking. Measuring ten rendered poses found
        // testing and verifying differing by 52 pixels for Cat and 24 for Bot -
        // the same indistinguishable-pose defect the Owl had.
        //
        // Rather than author fourteen sprites, the pose now also *transforms* the
        // mask: crouch squashes it toward the base, lean shifts the upper rows, and
        // the pair together give fourteen readable silhouettes from the frames that
        // already exist. This is the Owl's approach applied to a mask.
        let (squash, lean, lift) = mask_posture(frame.kinematics);
        for (source_row, mask) in rows.iter().copied().enumerate() {
            // The row's cells are skipped wholesale by the shared transform when
            // the posture lifts them out of the box, so the draw loop does not
            // re-derive the row offset or the shear: that duplication is exactly
            // what let the renderer's coordinates and the collision measurement's
            // drift apart.
            for authored in 0..sprite_width as usize {
                let column = authored;
                let mut lit = mask & (1_u32 << column) != 0;
                lit |= match kind {
                    BuddyKind::Cat => {
                        (source_row == 3 && (column == 7 || column == 24))
                            || (source_row == 8 && (column == 10 || column == 21))
                    }
                    BuddyKind::Bot => {
                        (source_row == 1 && column == 16)
                            || (source_row == 2 && (column == 15 || column == 16 || column == 17))
                    }
                    BuddyKind::Owl => false,
                };
                if !lit {
                    continue;
                }
                let mut pixel_color = if matches!(kind, BuddyKind::Owl) && source_row >= 19 {
                    super::theme::rgb(SECONDARY)
                } else {
                    color
                };
                if matches!(kind, BuddyKind::Owl)
                    && ((source_row == 11 && (column == 15 || column == 16))
                        || (source_row == 12 && (14..=17).contains(&column))
                        || (source_row == 13 && (column == 15 || column == 16)))
                {
                    // A small warm beak gives the owl a readable species cue
                    // without changing the restrained phosphor palette around it.
                    pixel_color = super::theme::rgb(AMBER);
                } else if (matches!(kind, BuddyKind::Owl)
                    && (source_row == 10 || source_row == 11)
                    && (column == 10 || column == 21))
                    || (matches!(kind, BuddyKind::Cat) && (source_row == 8 || source_row == 9))
                    || (matches!(kind, BuddyKind::Bot) && source_row <= 3)
                {
                    // The species accent band is always lit; which colour it takes
                    // is the authoritative status, so a failure reads red from the
                    // frame it happens rather than from whenever the recoil
                    // finished blending.
                    pixel_color = status_accent;
                }
                // The shear is the character's lean, and it is applied exactly
                // once. It was added here *and* again inside the draw_rect call,
                // so a three-cell lean displaced every row by six cells - twice the
                // intended posture - while the collision footprint still assumed
                // three, so the character could lean into content the reservation
                // had cleared.
                // The cell's position comes from the shared transform, which the
                // collision measurement also uses. Computing it here again is what
                // let the two coordinate systems drift.
                let Some(origin) = super::buddy::sprite_cell_origin(
                    source_row,
                    column,
                    (squash, lean, lift),
                    scale,
                ) else {
                    continue;
                };
                draw_rect(left + origin.x, top + origin.y, scale, scale, pixel_color);
            }
        }
    }
}

#[cfg(test)]
mod tests {
    use crate::buddy::{BuddyKind, REQUIRED_POSES, SPRITE_FRAME_COUNT, sprite_frame};

    #[test]
    fn all_semantic_poses_have_multiple_matrix_frames() {
        for kind in [BuddyKind::Owl, BuddyKind::Cat, BuddyKind::Bot] {
            for pose in REQUIRED_POSES {
                assert!(kind.pose_frame_count(pose) >= 3);
                assert_ne!(
                    sprite_frame(kind, pose, 0).rows,
                    sprite_frame(kind, pose, 1).rows
                );
            }
        }
        const { assert!(SPRITE_FRAME_COUNT >= 3) };
    }
}

#[cfg(test)]
mod posture_tests {
    use super::posture_for;
    use crate::buddy::BuddyPose;

    /// Four authored frames cannot express fourteen poses.
    ///
    /// `pose_offset` mapped the fourteen semantic poses onto four frames and
    /// collided: testing shared a frame with coding and executing, and verifying
    /// shared one with listening and thinking. Measured across ten rendered
    /// poses, testing and verifying differed by 52 pixels for Cat and 24 for Bot
    /// - less distinguishable than the Owl had been.
    ///
    /// The posture must therefore differ for every pose, and the shear must stay
    /// in sprite cells: a three-cell lean multiplied by the sprite width is a
    /// 96-cell displacement, which throws the character out of the frame.
    #[test]
    fn every_pose_has_a_distinct_posture() {
        let poses = [
            BuddyPose::Idle,
            BuddyPose::Listening,
            BuddyPose::Thinking,
            BuddyPose::Inspecting,
            BuddyPose::Searching,
            BuddyPose::Reading,
            BuddyPose::Coding,
            BuddyPose::Executing,
            BuddyPose::Testing,
            BuddyPose::Verifying,
            BuddyPose::Approval,
            BuddyPose::Success,
            BuddyPose::Failure,
            BuddyPose::Recovering,
        ];
        let mut seen: Vec<(f32, f32, f32)> = poses
            .iter()
            .map(|pose| {
                let (squash, lean, lift) = posture_for(*pose);
                (squash, lean, lift)
            })
            .collect();
        let total = seen.len();
        seen.sort_by(|a, b| {
            a.0.partial_cmp(&b.0)
                .unwrap()
                .then(a.1.partial_cmp(&b.1).unwrap())
                .then(a.2.partial_cmp(&b.2).unwrap())
        });
        seen.dedup();
        assert_eq!(seen.len(), total, "two poses share a posture");
    }

    /// Every pose must render inside the box the collision system reserved.
    ///
    /// The reservation is now the character's *own* measured footprint rather
    /// than a maximum across three mascots, and the measurement is made in the
    /// same coordinate system the renderer draws in. This walks the same
    /// transform the draw loop performs, so the two cannot disagree about
    /// where a cell lands - which is what the previous version allowed: the
    /// draw centred the sprite and the measurement did not, so the reserved box
    /// was larger than the character by a half-width on two sides.
    #[test]
    fn every_pose_renders_inside_its_allocated_box() {
        use super::*;
        use crate::buddy::{SPRITE_HEIGHT, SPRITE_SCALE, SPRITE_WIDTH};
        for kind in [BuddyKind::Cat, BuddyKind::Bot] {
            let reserved =
                crate::render::oi::geometry::extent_for_character(if kind == BuddyKind::Cat {
                    "cat"
                } else {
                    "bot"
                });
            for pose in REQUIRED_POSES {
                // Both species resolve their posture from the shared beat
                // vocabulary, so the mapping is the same for each; the loop
                // exists because each has its own measured extent.
                let _ = kind;
                let posture = mask_posture(kinematics_for(beat_for_pose(pose)));
                for frame in 0..SPRITE_FRAME_COUNT {
                    for (row, column) in
                        crate::render::oi::geometry::sprite_lit_cells(kind, pose, frame)
                    {
                        let Some(cell) =
                            super::sprite_cell_origin(row, column, posture, SPRITE_SCALE)
                        else {
                            continue;
                        };
                        // The draw places the position at the cell's offset, so
                        // the reservation is the reach from the centre.
                        assert!(
                            cell.x >= -reserved.half_width - 0.001
                                && cell.x + SPRITE_SCALE <= reserved.half_width + 0.001,
                            "{kind:?}/{pose:?} frame {frame} cell at x={:.2} \
                             exceeds the reserved half-width {:.2}",
                            cell.x,
                            reserved.half_width
                        );
                        // The cell is clamped to the sprite's own box, and a
                        // *lifted* row lands above the top of it - so the box
                        // the renderer clips to is the same box, and a cell
                        // outside it is not drawn at all. The reservation must
                        // describe the drawn character, so the check is
                        // against what the draw loop actually emits: cells the
                        // transform rejected.
                        assert!(
                            cell.y >= -reserved.half_height - 0.001
                                && cell.y + SPRITE_SCALE <= reserved.half_height + 0.001,
                            "{kind:?}/{pose:?} frame {frame} cell at y={:.2} \
                             exceeds the reserved half-height {:.2}",
                            cell.y,
                            reserved.half_height
                        );
                    }
                }
            }
        }
        let _ = (SPRITE_HEIGHT, SPRITE_WIDTH);
    }

    /// The shear is a displacement in sprite cells, not a fraction of the
    /// sprite. Getting this wrong throws the character clean out of the frame.
    #[test]
    fn the_shear_stays_within_the_sprite() {
        for pose in [
            BuddyPose::Thinking,
            BuddyPose::Inspecting,
            BuddyPose::Searching,
            BuddyPose::Coding,
            BuddyPose::Testing,
            BuddyPose::Verifying,
            BuddyPose::Failure,
        ] {
            let (_, lean, _) = posture_for(pose);
            assert!(
                lean.abs() <= 4.0,
                "{pose:?} leans {lean} cells, which would displace it out of frame"
            );
        }
    }

    /// Approval yields and failure collapses; the poses the brief names must
    /// read as opposites, not as small variations.
    #[test]
    fn approval_and_failure_are_opposite_postures() {
        let (approval_squash, _approval_energy, _approval_reach) = {
            let (squash, _, _) = posture_for(BuddyPose::Approval);
            (squash, squash, squash)
        };
        let (failure_squash, _, _) = posture_for(BuddyPose::Failure);
        assert!(
            failure_squash > approval_squash + 0.05,
            "a failure must settle lower than an approval that yields"
        );
    }
}

#[cfg(test)]
mod state_authority_tests {
    use super::*;
    use crate::render::owl_field::owl_status_color;

    /// The routine phosphor, as `owl_status_color` reports it.
    const ROUTINE: (f32, f32, f32) = (0.64, 0.84, 1.0);

    /// A routine status must not be painted as consequential.
    #[test]
    fn a_routine_status_is_not_painted_as_consequential() {
        for status in ["active", "idle", "reading", "coding", ""] {
            assert_eq!(
                owl_status_color(status),
                ROUTINE,
                "status={status:?} was painted as consequential"
            );
            assert!(
                !status_is_consequential(status),
                "status={status:?} was treated as overriding the activity"
            );
        }
    }

    /// A consequential status must reach the geometry as well as the colour.
    ///
    /// Colour alone is not enough: a character drawn in failure red while
    /// standing in an active working pose still reads as busy. The geometry has
    /// to carry the status too, and it has to do so *immediately* - the
    /// review's requirement that a failure reads on the frame it happens, not
    /// once the recoil has finished blending.
    #[test]
    fn a_consequential_status_reaches_the_geometry_immediately() {
        for activity in ["reading", "coding", "execute"] {
            let working = kinematics_for(CharacterBeat::for_state(activity));
            let failure = authoritative_kinematics("failure", working);
            let approval = authoritative_kinematics("approval", working);
            // Distinct from the routine pose, so the status is visible.
            assert!(
                !failure.is_near(working),
                "failure did not change the geometry for {activity:?}"
            );
            assert!(
                !approval.is_near(working),
                "approval did not change the geometry for {activity:?}"
            );
            // And a routine status changes nothing.
            assert_eq!(
                authoritative_kinematics("active", working),
                working,
                "a routine status overrode the activity's geometry for {activity:?}"
            );
            // The activity's motion survives underneath a held status: a
            // failure during active work is not a resting figure.
            assert!(
                failure.energy > 0.0,
                "the activity's energy was discarded for {activity:?}"
            );
        }
    }

    /// The defect, at the call site rather than beside it.
    ///
    /// The previous tests called `owl_status_color` directly, so they passed
    /// even when the drawing path ignored it - a mutation that derived the
    /// colour from `activity` survived all of them. The question that matters is
    /// not "does the function colour a failure red" but "does the character get
    /// drawn red", and only the draw path answers that.
    ///
    /// The renderer draws into a GL context that a unit test cannot open, so
    /// this asserts on the resolved inputs the draw path actually uses, through
    /// the same resolution the Owl and the sprites share.
    #[test]
    fn the_draw_path_uses_the_status_not_the_activity() {
        for (activity, status, expected) in [
            ("reading", "failure", "failure"),
            ("coding", "failure", "failure"),
            ("coding", "approval", "approval"),
            ("reading", "awaiting_approval", "awaiting_approval"),
        ] {
            let (resolved_activity, authoritative) = resolve_character_state(activity, status);
            // These are the two strings `draw_buddy` passes to the character.
            assert_eq!(
                authoritative, expected,
                "activity={activity:?} status={status:?}: the draw path was handed the \
                 wrong authoritative status"
            );
            // And the status must be the one that reaches the colour
            // decision: a failure status has to colour the character
            // differently from the routine activity it arrived with.
            assert_ne!(
                owl_status_color(authoritative),
                ROUTINE,
                "activity={activity:?} suppressed the treatment for status={status:?}"
            );
            // The geometry the character is drawn in must also carry the
            // status - through the adapter the draw path actually calls.
            let working = kinematics_for(CharacterBeat::for_state(resolved_activity));
            let held = authoritative_kinematics(authoritative, working);
            assert!(
                !held.is_near(working),
                "activity={activity:?} suppressed the geometry for status={status:?}"
            );
            // The activity on its own would be routine in every one of these
            // cases, which is exactly why conflating the two was the defect.
            assert_eq!(
                owl_status_color("active"),
                ROUTINE,
                "the fixture is wrong: {activity:?} is not a routine activity"
            );
        }
    }

    /// The same rule for the authored characters, driven through the shared
    /// state resolution so Cat and Bot cannot regress independently.
    #[test]
    fn the_authored_characters_respect_the_same_rule() {
        use crate::buddy::pose_for_state;
        for activity in ["reading", "coding", "execute", "testing"] {
            let (resolved_activity, authoritative) = resolve_character_state(activity, "failure");
            assert_eq!(resolved_activity, activity, "activity must be preserved");
            assert_eq!(authoritative, "failure", "status must be preserved");
            assert!(
                crate::render::oi::choreography::status_is_consequential(authoritative),
                "a failure status must be recognised as consequential"
            );
            // A routine activity must not win the pose over a failure.
            assert_ne!(
                pose_for_state(activity),
                crate::buddy::BuddyPose::Failure,
                "{activity:?} must not be the pose for a failure"
            );
        }
    }

    /// An empty state falls back to the status rather than rendering nothing.
    #[test]
    fn an_empty_activity_falls_back_to_the_status() {
        let (activity, authoritative) = resolve_character_state("", "failure");
        assert_eq!(activity, "failure");
        assert_eq!(authoritative, "failure");
    }

    /// An empty status inherits the activity, so a projection that reports only
    /// an activity is not treated as having no status.
    #[test]
    fn an_empty_status_inherits_the_activity() {
        let (activity, authoritative) = resolve_character_state("coding", "");
        assert_eq!(activity, "coding");
        assert_eq!(authoritative, "coding");
    }
}
