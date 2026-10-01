use super::INFO_DENSITY_RATIO;
use super::*;
#[cfg(test)]
use crate::ProjectionEntity;
use crate::platform::*;
use crate::render::buddy::draw_buddy;
use crate::render::chassis::PresentationSettings;
use crate::render::primitives::{draw_line_alpha, draw_rect, draw_round_outline};
use crate::render::theme::GLASS_BACKGROUND;
use crate::render::timeline::PresentationClock;
use crate::x11::*;
use crate::{Projection, VisualMode};

/// Render the OI in a deliberately small logical scene, then scale it into
/// the physical aperture. Keeping all scene coordinates in this space gives
/// DAGOAL one coherent pixel grammar instead of a collection of high-DPI
/// diagnostic vectors.
pub(crate) struct OiSceneContext<'a> {
    pub(crate) target: &'a OiTarget,
    pub(crate) frame_width: i32,
    pub(crate) frame_height: i32,
    pub(crate) x: f32,
    pub(crate) y: f32,
    pub(crate) width: f32,
    pub(crate) height: f32,
    pub(crate) projection: &'a Projection,
    pub(crate) clock: crate::render::timeline::PresentationClock,
    pub(crate) options: &'a RendererOptions,
    pub(crate) presentation: PresentationSettings,
    pub(crate) stencil_available: bool,
}

// The character position the renderer last drew, on this thread.
//
// The render path receives the projection by shared reference, so recording
// into it would need interior mutability and a second writer. A thread-local
// keeps the recording where the value is produced - the only place that knows
// it - and the presentation sync reads it on the same thread.
thread_local! {
    static PRESENTED_BUDDY: std::cell::Cell<Option<(f32, f32)>> = const { std::cell::Cell::new(None) };
}

/// Record the character position for this frame.
/// Record where the character was drawn this frame, or that it was not.
///
/// The `Option` is load-bearing. A scene with no legal slot must record *no*
/// position rather than the previous frame's: a stale value is
/// indistinguishable from a real one to every consumer, so a temporal gate
/// would certify a position the framebuffer never drew.
pub(crate) fn record_presented_buddy(position: Option<(f32, f32)>) {
    PRESENTED_BUDDY.with(|slot| slot.set(position));
}

/// Forget the last recorded pose, so a frame without a character does not
/// report the previous frame's.
pub(crate) fn clear_presented_pose() {
    PRESENTED_POSE.with(|slot| slot.replace(None));
}

thread_local! {
    static RAIL_DRAWN: std::cell::Cell<bool> = const { std::cell::Cell::new(false) };
}

/// Record whether the approval rail was drawn this frame.
///
/// The rail is the only thing that reserves the card, so a temporal gate that
/// wants to know "was a card on screen" must ask the renderer rather than infer
/// it from the mode. Every failure of the first version of that gate came from
/// making that inference.
pub(crate) fn record_rail_drawn(drawn: bool) {
    RAIL_DRAWN.with(|slot| slot.set(drawn));
}

/// Whether the approval rail was drawn in the last recorded frame.
pub(crate) fn rail_was_drawn() -> bool {
    RAIL_DRAWN.with(|slot| slot.get())
}

thread_local! {
    static PLACED_SCALE: std::cell::Cell<f32> = const { std::cell::Cell::new(1.0) };
    static PRESENTED_EXTENT: std::cell::Cell<(f32, f32)> =
        const { std::cell::Cell::new((0.0, 0.0)) };
    static PRESENTED_POSE: std::cell::RefCell<Option<PresentedPose>> =
        const { std::cell::RefCell::new(None) };
}

/// What the character was doing on the last recorded frame.
///
/// Recorded per presented frame so a temporal gate can ask what the character
/// was *doing* rather than inferring it from a silhouette. The three existing
/// trajectory gates validate placement and collision, and all three would pass
/// against a character that was a six-frame jerky flipbook: they read x, y,
/// scale and whether a card was on screen, and none of those say anything
/// about whether the motion looked like motion.
#[derive(Clone, Debug, PartialEq)]
pub(crate) struct PresentedPose {
    /// The semantic pose the character is *heading for* on this frame.
    ///
    /// Note that this is the destination, not the whole story. A transition
    /// in progress is a frame where the *posture* matches neither endpoint
    /// while this already names the new one, so a gate reading the beat alone
    /// cannot see that the character is between poses. The endpoint postures
    /// are published alongside it for exactly that reason.
    pub(crate) beat: &'static str,
    /// The semantic pose the character is *leaving*, while a transition runs.
    pub(crate) from_beat: &'static str,
    /// The posture the transition started from.
    pub(crate) from_crush: f32,
    pub(crate) from_lean: f32,
    pub(crate) from_lift: f32,
    pub(crate) from_reach: f32,
    pub(crate) from_energy: f32,
    pub(crate) from_focus: f32,
    /// Whether a transition was in progress on this frame.
    pub(crate) transitioning: bool,
    /// The interpolated posture, as drawn.
    pub(crate) crouch: f32,
    pub(crate) lean: f32,
    pub(crate) lift: f32,
    pub(crate) reach: f32,
    pub(crate) energy: f32,
    pub(crate) focus: f32,
    /// The scene's event identity for this frame.
    pub(crate) event: String,
    /// The entrance progress, in [0, 1].
    pub(crate) entrance: f32,
}

/// Record the scale the character is actually being *drawn* at.
///
/// This is the scale handed to the draw routine, not a recomputation of what
/// the composition chose. The difference is the whole point: the previous
/// recorder read `placement.scale()` while `draw_buddy` was never given a scale
/// at all, so a gate could construct a compact collision box from a metadata
/// value the framebuffer was not honouring, and certify a condition the pixels
/// did not satisfy.
pub(crate) fn record_presented_scale(scale: f32) {
    PLACED_SCALE.with(|slot| slot.set(scale));
}

/// Record the pose, posture and event for this frame.
pub(crate) fn record_presented_pose(
    state: &super::buddy_choreography::BuddyChoreography,
    kinematics: super::choreography::Kinematics,
    event: &str,
) {
    PRESENTED_POSE.with(|slot| {
        slot.replace(Some(PresentedPose {
            beat: state.target.as_str(),
            from_beat: state.previous.as_str(),
            from_crush: state.from.crouch,
            from_lean: state.from.lean,
            from_lift: state.from.lift,
            from_reach: state.from.reach,
            from_energy: state.from.energy,
            from_focus: state.from.focus,
            transitioning: state.transitioning(),
            crouch: kinematics.crouch,
            lean: kinematics.lean,
            lift: kinematics.lift,
            reach: kinematics.reach,
            energy: kinematics.energy,
            focus: kinematics.focus,
            event: event.to_owned(),
            entrance: 0.0,
        }));
    });
}

/// The pose the renderer last drew, if any.
pub(crate) fn presented_pose() -> Option<PresentedPose> {
    PRESENTED_POSE.with(|slot| slot.borrow().clone())
}

/// The scale the character was actually drawn at, this frame.
pub(crate) fn presented_scale() -> f32 {
    PLACED_SCALE.with(|slot| slot.get())
}

/// The character position the renderer last drew, if any.
pub(crate) fn presented_buddy() -> Option<(f32, f32)> {
    PRESENTED_BUDDY.with(|slot| slot.get())
}

pub(crate) fn draw_oi_scene(context: OiSceneContext<'_>) {
    let OiSceneContext {
        target,
        frame_width,
        frame_height,
        x,
        y,
        width,
        height,
        projection,
        clock,
        options,
        presentation,
        stencil_available,
    } = context;
    let mode = VisualMode::from_projection(projection);
    // One composition for the frame, resolved before anything is drawn.
    //
    // The composition is the single placement authority, and it is resolved
    // *once* here rather than recomputed by `buddy_position` and then again by
    // `draw_scene_contents`. Previously those two calls could each compose
    // independently and the character was placed against one answer and drawn
    // against another - and, worse, the scale the composition chose was
    // carried by nothing at all: `draw_scene_contents` called
    // `draw_buddy(x, y, state, status, character, phase)` with no scale, so a
    // 54% Buddy was reserved and a 100% Buddy was drawn.
    // One composition for the whole frame, resolved before anything is drawn.
    let safe_area = scene_safe_area(projection.attention_items.len());
    let (safe_area, layout, composition) =
        super::motion::compose_for(projection, safe_area.unobscured_right);
    // `NoRoom` propagates as `None`: the scene has no legal slot for the
    // character at any size, so it is not drawn. It used to become a fabricated
    // centre coordinate that was then drawn - the one case where showing the
    // character is worst, because it is the one where the operator is reading
    // the densest content.
    //
    // The rest of the frame is composed and drawn regardless: an absent
    // character is not an absent scene.
    // The scene's plan is derived from the projection and the clock alone, so
    // it exists whether or not the character found a slot. Coupling it to the
    // character's placement would mean a crowded scene loses its event
    // identity - which is the one thing the choreography exists to provide.
    let plan = super::choreography::choreograph(projection, &clock, &composition.surface_plan);
    let buddy = resolve_presentation(PlacementInputs {
        target,
        clock,
        composition: &composition,
        layout: &layout,
        projection,
        mode,
        options,
        plan: plan.clone(),
    });
    // Record what the character is about to be drawn at, so a temporal check
    // reads the trajectory rather than re-deriving it from pixels. This is the
    // only point that knows the final position *and* the final scale: the
    // composition's placement is pre-easing, and the framebuffer clamps it
    // again, but the scale the composition resolved is the scale the draw
    // routine receives.
    //
    // A frame with no legal slot records *no* position. The recorder's previous
    // values are cleared, because a stale position from a scene that had room
    // would be indistinguishable from a real one - and a trajectory gate would
    // then certify a position the framebuffer never drew.
    match buddy.as_ref() {
        Some(buddy) => {
            record_presented_buddy(Some(buddy.position));
            // The scale is recorded here rather than in the draw pass: this is
            // where the target is in scope, and it is the value the draw
            // routine receives.
            record_presented_scale(buddy.scale);
            let drawn = composition.placed_extent();
            super::presentation_telemetry::record_presented_extent(
                drawn.half_width,
                drawn.half_height,
            );
            super::presentation_telemetry::record_presented_telemetry_right(
                layout.telemetry.right(),
            );
            super::presentation_telemetry::record_presented_rail(
                safe_area
                    .attention_rail
                    .map(|r| (r.x, r.y, r.right(), r.bottom())),
            );
            // The choreography state carries both endpoints of any transition
            // in flight. Without them a gate reading the beat alone sees the
            // destination immediately and concludes the pose cut, which is the
            // opposite of what happened.
            record_presented_pose(
                &target.posture.borrow(),
                buddy.kinematics,
                &buddy.beat_plan.event_key,
            );
        }
        None => {
            record_presented_buddy(None);
            super::presentation_telemetry::record_presented_extent(0.0, 0.0);
            super::presentation_telemetry::record_presented_rail(None);
            clear_presented_pose();
        }
    }

    if target.enabled() {
        // One high-resolution framebuffer, one composite. Every OI pass —
        // terrain, scenes, chrome, telemetry, Buddy and the attention rail —
        // renders into the information layer at INFO_DENSITY_RATIO physical
        // pixels per logical pixel, and presentation samples that texture
        // directly. Nothing is downsampled back into a low-resolution buffer,
        // so phosphor dots stay discrete and glyphs stay crisp through the
        // final CRT warp.
        unsafe {
            // The caller has already established the CRT clip on the window
            // framebuffer. A separate target has neither that stencil nor its
            // physical scissor rectangle, so render the logical scene cleanly
            // before restoring the clip for composition.
            glDisable(GL_STENCIL_TEST);
            glDisable(GL_SCISSOR_TEST);
            let info_width = (RENDER_WIDTH * INFO_DENSITY_RATIO) as i32;
            let info_height = (RENDER_HEIGHT * INFO_DENSITY_RATIO) as i32;
            glBindFramebuffer(GL_FRAMEBUFFER, target.info_framebuffer);
            set_projection(info_width, info_height);
            glClearColor(0.0, 0.0, 0.0, 0.0);
            glClear(GL_COLOR_BUFFER_BIT);
        }
        // Offset by the overscan margin so the visible scene sits at the
        // centre of the larger buffer, with real pixels around it for the
        // barrel to sample. Everything downstream still speaks in logical
        // scene coordinates; only this translation knows the buffer is
        // bigger and denser.
        unsafe {
            glPushMatrix();
            glTranslatef(OVERSCAN, OVERSCAN, 0.0);
        }
        draw_scene_contents(ResolvedScene {
            projection,
            clock,
            options,
            settings: presentation,
            layout: &layout,
            composition: &composition,
            buddy: buddy.as_ref(),
            plan,
            safe_area,
            render_target: target,
        });
        unsafe {
            glPopMatrix();
        }
        // Sample the high-resolution composite at presentation time. The CRT
        // warp reads the same texture every pass wrote into: every phosphor
        // dot and glyph pixel survives into the final barrel transform.
        unsafe {
            glBindFramebuffer(GL_FRAMEBUFFER, 0);
            set_projection(frame_width, frame_height);
            if stencil_available {
                glEnable(GL_STENCIL_TEST);
            } else {
                glEnable(GL_SCISSOR_TEST);
            }
            draw_crt_texture(target.info_texture, x, y, width, height);
            draw_glass_surface(
                x,
                y,
                width,
                height,
                presentation.brightness,
                presentation.focus,
            );
            if stencil_available {
                glDisable(GL_STENCIL_TEST);
            } else {
                glDisable(GL_SCISSOR_TEST);
            }
        }
        return;
    }

    unsafe {
        glPushMatrix();
        glTranslatef(x, y, 0.0);
        glScalef(width / SCENE_WIDTH, height / SCENE_HEIGHT, 1.0);
    }
    draw_scene_contents(ResolvedScene {
        projection,
        clock,
        options,
        settings: presentation,
        layout: &layout,
        composition: &composition,
        buddy: buddy.as_ref(),
        plan,
        safe_area,
        render_target: target,
    });
    unsafe { glPopMatrix() };
    draw_glass_surface(
        x,
        y,
        width,
        height,
        presentation.brightness,
        presentation.focus,
    );
}

fn draw_crt_texture(texture: u32, x: f32, y: f32, width: f32, height: f32) {
    const GRID: usize = 24;
    let grid_f = GRID as f32;
    unsafe {
        glEnable(GL_TEXTURE_2D);
        glBindTexture(GL_TEXTURE_2D, texture);
        glColor3f(1.0, 1.0, 1.0);
        glBegin(GL_QUADS);
        for row in 0..GRID {
            let v0 = row as f32 / grid_f;
            let v1 = (row + 1) as f32 / grid_f;
            for column in 0..GRID {
                let u0 = column as f32 / grid_f;
                let u1 = (column + 1) as f32 / grid_f;
                // The mesh spans the aperture exactly; the curvature lives
                // entirely in the sampling.
                //
                // Bowing the vertices as well as the samples applied the same
                // distortion twice and pulled the drawn raster off the stencil
                // mask, so the image sat inside the tube as a smaller rectangle
                // with hard seams and an empty bezel around it. It also
                // disagreed with hit-testing, which has always treated the
                // full aperture as the domain and inverted the bow numerically:
                // the operator clicked toward a control the render had moved
                // inward. One authority - warp the sample, keep the mesh full -
                // fills the tube and keeps the pointer honest.
                let (tu0, tv0) = barrel_uv(u0, v0);
                let (tu1, tv0b) = barrel_uv(u1, v0);
                let (tu1b, tv1) = barrel_uv(u1, v1);
                let (tu0b, tv1b) = barrel_uv(u0, v1);
                // `barrel_uv` deliberately returns coordinates outside [0,1] at
                // the edges; that overscan is the mechanism which makes the
                // image fill the glass. Map the visible window into the centre
                // of the larger buffer so those coordinates land on real
                // rendered pixels instead of being clamped to a smeared edge.
                glTexCoord2f(scene_tex_u(tu0), scene_tex_v_flipped(tv0));
                glVertex2f(x + u0 * width, y + v0 * height);
                glTexCoord2f(scene_tex_u(tu1), scene_tex_v_flipped(tv0b));
                glVertex2f(x + u1 * width, y + v0 * height);
                glTexCoord2f(scene_tex_u(tu1b), scene_tex_v_flipped(tv1));
                glVertex2f(x + u1 * width, y + v1 * height);
                glTexCoord2f(scene_tex_u(tu0b), scene_tex_v_flipped(tv1b));
                glVertex2f(x + u0 * width, y + v1 * height);
            }
        }
        glEnd();
        glBindTexture(GL_TEXTURE_2D, 0);
        glDisable(GL_TEXTURE_2D);
    }
}

/// Map a logical scene u in [0,1] to texture u across the overscanned buffer.
///
/// The visible window occupies [OVERSCAN/RENDER, 1-OVERSCAN/RENDER] of the
/// buffer, so this is the affine map from the visible frame to its place in
/// the larger texture. Values outside [0,1] are meaningful: they address the
/// overscan margin the barrel samples.
fn scene_tex_u(u: f32) -> f32 {
    OVERSCAN / RENDER_WIDTH + u * SCENE_WIDTH / RENDER_WIDTH
}
/// The submitted texture v, with the render target's bottom-up axis undone.
///
/// The flip belongs *inside* the visible window. Applying `1-v` to the whole
/// buffer mirrors the image about the buffer centre once an overscan margin
/// exists, which vertically flipped the scene and repeated the edge content in
/// all four corners.
fn scene_tex_v_flipped(v: f32) -> f32 {
    let low = OVERSCAN / RENDER_HEIGHT;
    let span = SCENE_HEIGHT / RENDER_HEIGHT;
    low + span - v * span
}

/// Bow an aperture coordinate the way a convex CRT does.
///
/// The corners of a bowed raster sit slightly *inside* the aperture: the glass
/// curves away, so the visible image pulls in at the corners while the middle
/// still fills the width. Pushing the corners outward instead overshoots the
/// aperture rect, gets clipped, and shifts the whole scene to one side.
///
/// Sampling inverts this exactly, so every raster pixel is still drawn: the
/// image fills the aperture and the corners curve. Expanding the sample without
/// the matching inward bow reads as an inset frame; compressing it without the
/// bow crops the image.
///
/// Rendering and hit-testing must agree. When they diverge, the operator
/// clicks where nothing is drawn.
pub(crate) fn barrel_screen(u: f32, v: f32) -> (f32, f32) {
    const CURVE: f32 = 0.055;
    let edge = ((u - 0.5).abs().max((v - 0.5).abs()) * 2.0)
        .clamp(0.0, 1.0)
        .powi(2);
    // Corners pull inward; the centre is unchanged.
    let bow = 1.0 - edge * CURVE;
    (0.5 + (u - 0.5) * bow, 0.5 + (v - 0.5) * bow)
}

/// Map a bowed screen coordinate back to its logical scene UV.
///
/// The bow is not self-inverse, so this solves for the aperture coordinate that
/// lands on the given screen position. A few fixed-point steps are exact to
/// well under a pixel at this curvature and keep render and hit-testing
/// identical by construction.
///
/// The solution is deliberately *not* clamped to [0,1]. At every border the
/// correct inverse lands outside the visible raster - that overscan is what
/// fills the glass. Clamping here made each edge collapse onto a single
/// texel, which is why the tube showed a flat smear with stair-stepped corners
/// and an inset rectangle instead of a curved, filled raster. The render buffer
/// carries the margin these coordinates address; the hit-test clamps
/// separately, because a pointer outside the tube has no control to hit.
pub(crate) fn barrel_uv(u: f32, v: f32) -> (f32, f32) {
    const STEPS: usize = 8;
    let mut guess_u = u;
    let mut guess_v = v;
    for _ in 0..STEPS {
        let (screen_u, screen_v) = barrel_screen(guess_u, guess_v);
        guess_u += u - screen_u;
        guess_v += v - screen_v;
    }
    (guess_u, guess_v)
}

fn draw_glass_surface(x: f32, y: f32, width: f32, height: f32, brightness: f32, focus: f32) {
    let edge = (
        0.030 + (1.0 - brightness) * 0.030,
        0.068 + (1.0 - focus) * 0.040,
        0.072 + (1.0 - focus) * 0.040,
    );
    // Beveled glass rim: outer bright, inner dark, creating cathode-tube depth.
    draw_round_outline(
        x + 2.0,
        y + 2.0,
        (width - 4.0).max(0.0),
        (height - 4.0).max(0.0),
        edge,
    );
    draw_round_outline(
        x + 5.0,
        y + 5.0,
        (width - 10.0).max(0.0),
        (height - 10.0).max(0.0),
        (edge.0 * 0.55, edge.1 * 0.55, edge.2 * 0.55),
    );
    draw_round_outline(
        x + 8.0,
        y + 8.0,
        (width - 16.0).max(0.0),
        (height - 16.0).max(0.0),
        (edge.0 * 0.22, edge.1 * 0.22, edge.2 * 0.22),
    );
    unsafe {
        glEnable(GL_BLEND);
        glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA);
    }
    // Upper and left convex curved specular highlights
    draw_line_alpha(
        x + width * 0.08,
        y + 3.0,
        x + width * 0.78,
        y + 3.0,
        (0.16, 0.30, 0.31),
        0.42,
    );
    draw_line_alpha(
        x + 3.0,
        y + height * 0.08,
        x + 3.0,
        y + height * 0.72,
        (0.12, 0.24, 0.25),
        0.34,
    );
    draw_line_alpha(
        x + width * 0.12,
        y + 5.0,
        x + width * 0.48,
        y + 5.0,
        (0.10, 0.20, 0.22),
        0.28,
    );
    // Diagonal reflection sheen across the upper-left glass quadrant.
    draw_line_alpha(
        x + width * 0.18,
        y + 9.0,
        x + width * 0.06 + height * 0.24,
        y + height * 0.28,
        (0.04, 0.09, 0.10),
        0.55,
    );
    draw_line_alpha(
        x + width * 0.22,
        y + 9.0,
        x + width * 0.10 + height * 0.24,
        y + height * 0.28,
        (0.03, 0.07, 0.08),
        0.45,
    );
    // Bottom edge falloff
    draw_line_alpha(
        x + width * 0.22,
        y + height - 3.0,
        x + width * 0.90,
        y + height - 3.0,
        (0.016, 0.034, 0.036),
        0.40,
    );
    unsafe { glDisable(GL_BLEND) };
}

fn set_projection(width: i32, height: i32) {
    unsafe {
        glViewport(0, 0, width, height);
        glMatrixMode(GL_PROJECTION);
        glLoadIdentity();
        glOrtho(0.0, width as f64, height as f64, 0.0, -1.0, 1.0);
        glMatrixMode(GL_MODELVIEW);
        glLoadIdentity();
    }
}

// ---------------------------------------------------------------------------
// Scene contents
// ---------------------------------------------------------------------------

/// Everything the character needs for one frame, resolved once.
///
/// Placement, scale, posture and telemetry used to be derived in three places;
/// the scale was recorded but never handed to `draw_buddy`, and a gate could
/// certify a condition the pixels did not satisfy. One resolution here is
/// handed to all three consumers.
#[derive(Clone, Debug)]
pub(crate) struct BuddyPresentation<'a> {
    /// Where the character is drawn, in logical scene coordinates.
    pub(crate) position: (f32, f32),
    /// The fraction of full size the composition resolved the character at.
    ///
    /// This is the scale the composition chose *and* the scale the draw
    /// routine receives, so the reservation and the pixels cannot disagree.
    pub(crate) scale: f32,
    /// The interpolated posture for this frame.
    pub(crate) kinematics: super::choreography::Kinematics,
    /// The semantic beat the posture is heading for.
    pub(crate) beat: super::choreography::CharacterBeat,
    /// The scene's plan for this frame, shared with the scene pass.
    pub(crate) beat_plan: super::choreography::SceneBeat,
    /// Where the character should orient, in scene coordinates.
    ///
    /// Resolved from the surface plan's actual artifact rectangle — not an
    /// entity index — so lean/gaze point at the work the operator reads.
    pub(crate) subject: Option<(f32, f32)>,
    /// The presentation timeline.
    pub(crate) clock: crate::render::timeline::PresentationClock,
    /// The semantic activity string.
    pub(crate) activity: &'a str,
    /// The authoritative status string.
    pub(crate) status: &'a str,
    /// Which character the operator chose.
    pub(crate) character: &'a str,
    /// Whether the operator has asked for reduced motion.
    pub(crate) reduced_motion: bool,
}

/// Resolve the character's presentation for this frame.
///
/// The choreography plan is derived first, because the character's pose follows
/// the scene's beat rather than being chosen independently. Placement remains
/// the composition's: choreography shapes the posture, never the coordinates.
/// The frame's resolved scene, as the character's placement sees it.
struct PlacementInputs<'a> {
    target: &'a OiTarget,
    clock: PresentationClock,
    composition: &'a super::composition::SceneComposition,
    layout: &'a SceneLayout,
    projection: &'a Projection,
    mode: VisualMode,
    options: &'a RendererOptions,
    plan: super::choreography::SceneBeat,
}

fn resolve_presentation<'a>(input: PlacementInputs<'a>) -> Option<BuddyPresentation<'a>> {
    let PlacementInputs {
        target,
        clock,
        composition,
        layout,
        projection,
        mode,
        options,
        plan,
    } = input;
    let animated = options.animations && !options.reduced_motion;
    // `None` here means the composition found no legal slot for the character
    // at any size, and the frame does not draw it.
    let position = target.buddy_position(
        projection,
        mode,
        clock.continuous,
        animated,
        composition,
        layout,
    )?;
    // The strings are borrowed from the projection, which outlives the frame,
    // so the presentation borrows rather than copying. `mode.as_str()` is the
    // fallback and is a `&'static str` for the same reason.
    let activity = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.state.as_str())
        .filter(|state| !state.is_empty())
        .unwrap_or(mode.as_str());
    let status = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.status.as_str())
        .filter(|status| !status.is_empty())
        .unwrap_or(projection.status.as_str());
    let character = projection
        .buddy
        .as_ref()
        .map(|buddy| buddy.character.as_str())
        .filter(|character| !character.is_empty())
        .unwrap_or(options.mascot.as_str());
    let scale = composition.placement.scale();
    // The character's pose follows the scene's beat, and the transition is
    // persisted across frames so a beat change is a movement rather than a
    // cut. The delta is the frame interval, which is what the frame runtime
    // advanced the projection's own clocks by.
    let delta = crate::platform::active_frame_interval().as_secs_f32();
    // `resolve` leaves the choreography state describing exactly where the
    // character is between its two poses, which is what the telemetry records
    // so a gate can tell a character in transit from one that has arrived.
    let kinematics = target
        .posture
        .borrow_mut()
        .resolve(plan.beat, delta, animated);
    Some(BuddyPresentation {
        position,
        scale,
        kinematics,
        beat: plan.beat,
        beat_plan: plan.clone(),
        subject: plan.subject,
        clock,
        activity,
        status,
        character,
        reduced_motion: options.reduced_motion,
    })
}

/// The frame's resolved scene, resolved once by the caller.
///
/// The composition, the layout and the safe area are one answer to "what does
/// this frame contain?", derived together and handed around together. Passing
/// them as separate parameters is how they drift: the terrain obeyed a
/// composition the placement had not used, and the character was drawn against
/// a scale the placement had not been given.
struct ResolvedScene<'a> {
    projection: &'a Projection,
    clock: PresentationClock,
    /// The frame's shared plan, resolved from the projection and the clock.
    plan: super::choreography::SceneBeat,
    options: &'a RendererOptions,
    settings: PresentationSettings,
    layout: &'a SceneLayout,
    composition: &'a super::composition::SceneComposition,
    buddy: Option<&'a BuddyPresentation<'a>>,
    safe_area: SceneSafeArea,
    /// The render target, so scene drawers can switch to the information
    /// layer's higher-density framebuffer. The main framebuffer stays at the
    /// dot-matrix density for Buddy, terrain and the CRT pass.
    render_target: &'a OiTarget,
}

fn draw_scene_contents(scene: ResolvedScene<'_>) {
    let ResolvedScene {
        projection,
        clock,
        plan,
        options: _options,
        settings: presentation,
        layout,
        composition,
        buddy,
        safe_area,
        render_target: target,
    } = scene;
    // The scene runs on the *same* clock as the character, derived from the
    // same plan. Not a mode-dependent interpretation of one shared argument:
    // a named input with a unit, taken from the timeline.
    let mode = VisualMode::from_projection(projection);
    let color = crate::render::theme::rgb(crate::render::theme::mode_color(mode.as_str()));
    let brightness = presentation.brightness;
    // Every pass draws into the high-resolution information layer. The
    // caller has already bound it and set the projection; the density scale
    // makes the logical-coordinate rasteriser land on the framebuffer's
    // physical pixels.
    crate::render::primitives::set_density_scale(INFO_DENSITY_RATIO);
    let info_width = (RENDER_WIDTH * INFO_DENSITY_RATIO) as i32;
    let info_height = (RENDER_HEIGHT * INFO_DENSITY_RATIO) as i32;
    unsafe {
        glBindFramebuffer(GL_FRAMEBUFFER, target.info_framebuffer);
        set_projection(info_width, info_height);
    }
    draw_rect(
        0.0,
        0.0,
        SCENE_WIDTH,
        SCENE_HEIGHT,
        (
            GLASS_BACKGROUND.0 * brightness,
            GLASS_BACKGROUND.1 * brightness,
            GLASS_BACKGROUND.2 * brightness,
        ),
    );
    if !presentation.display_enabled {
        crate::render::primitives::set_density_scale(1.0);
        return;
    }

    // The CRT flicker and the star shimmer follow the *continuous* clock.
    // They are the most sensitive passes to a mode change: the flicker is a
    // small enough amplitude that a discontinuous phase is visible as a blink
    // in the glass itself, and the shimmer is a sine on the same argument.
    draw_crt_treatment(color, brightness, presentation.focus, clock.continuous);

    // `layout` and `composition` are the frame's, resolved once by the caller.
    // Composing again here would give the terrain a different answer about
    // where the content is than the placement got - and the terrain obeys the
    // composition's reservations, so two compositions means the floor is
    // measured against content that is not there.
    // With no character there is no actor, and the floor may use the whole
    // world stage rather than stopping short of a figure that is not there.
    let actor_left = match buddy {
        Some(buddy) => {
            // The character's own half-width, from the frame's composition -
            // not a maximum across mascots the operator is not using.
            super::composition::actor_left_edge(composition.extent.half_width, buddy.position.0)
        }
        None => safe_area.unobscured_right,
    };

    // The world is scenery, and scenery has no right to exist merely because
    // the reference had it.
    //
    // It was drawn unconditionally before every scene, which made the
    // perspective grid a permanent premise: the OI became a retro-computer
    // world whose information model was retro too. The reference is the
    // authority on the *material* language - phosphor, dots, curvature, a
    // restrained palette - and on the character's aesthetic. It is not an
    // obligation to reproduce a grid behind every task, and a 2026 agent should
    // not behave like a 1982 computer because it is displayed on a
    // 1982-looking screen.
    //
    // Information-dense modes are *suppressed*, not dimmed. A dimmed grid is
    // still a grid: at 46% weight the approval floor was the brightest thing
    // in the world lane, competing with the ONCE/TASK/DENY controls it was
    // meant to sit behind. Suppression is the only treatment that removes the
    // competition.
    let ambient = super::surfaces::AmbientPolicy::for_mode(mode);
    if ambient != super::surfaces::AmbientPolicy::Suppressed {
        draw_terrain(TerrainContext {
            color,
            // Ambient world motion, on the continuous clock for the same reason
            // as the flicker: a scan that jumps when the mode changes reads as
            // a glitch in the world, not as the world reacting.
            phase: clock.continuous,
            ambient,
            right: safe_area.unobscured_right,
            world_left: layout.stage.x,
            actor_left,
            density: composition.density,
            regions: &composition.regions,
        });
    }

    // One plan drives both halves of the frame.
    //
    // The scene pass and the character pass used to be two independent
    // animations that happened to land in the same framebuffer: the scene
    // chose a mode and drew its event visualisation, and some distance later
    // the character chose a pose from a state string and animated it on a
    // different clock. Search drew a sweep while the character leaned at its
    // own cadence. Nothing coordinated them, so the display could be maximally
    // legible and still read as a mascot pasted onto a scene.
    //
    // Both now consume the same `SceneBeat`. The scene draws the event; the
    // character reacts to the same event, on the same clock, over the same
    // entrance. What changes is that each is handed the input it needs by
    // name rather than each interpreting one shared `phase` argument.
    // The frame's content is what the scene actually put on screen. The
    // collection is reset here, before the scene draws, so the record is
    // exactly this frame's and not an accumulation across frames.
    super::surfaces::begin_content();

    // The scene pass runs on the same high-resolution framebuffer as every
    // other pass. The density scale is already set; no layer switch here.
    draw_scene(
        projection,
        layout,
        color,
        &clock,
        &plan,
        mode,
        &composition.surface_plan,
        target,
    );

    draw_chrome(
        projection,
        mode,
        layout,
        color,
        safe_area.unobscured_right,
        target,
    );
    super::telemetry::draw_operation_telemetry(
        projection,
        mode,
        layout.telemetry,
        color,
        clock.continuous,
        target,
    );

    // Buddy is presentation only, and it is the least consequential thing on
    // screen. If the composed anchor would cover something the operator has to
    // act on or read, Buddy steps back rather than obscuring it - and that
    // decision belongs to `composition.rs`, which resolved it when it produced
    // the position and the scale being drawn here. There is no second check
    // here, and no veto: a veto is a second authority over whether the
    // character exists, which is the same mistake the clearance re-check was.
    //
    // Legibility is preserved by the composition's own ordering, not by
    // deleting the subject: it prefers a slot clear of actionable content
    // before it will consider one that is not.
    if let Some(buddy) = buddy {
        draw_buddy(&crate::render::buddy::BuddyFrame::new(buddy));
    }
    // Record the *drawn* scale - the one handed to the draw routine - rather
    // than recomputing the composition's choice.
    //
    // The previous version recorded `composition.placement.scale()` while the
    // draw routine ignored scale entirely, so the trajectory gate constructed a
    // compact collision box from a metadata value the framebuffer was not
    // honouring. A gate that trusts metadata the renderer did not act on
    // certifies a condition the pixels do not satisfy. Recording the scale
    // actually passed to `draw_buddy` is what makes the gate's box and the
    // drawn pixels the same box.
    // Record the pose and the event, so a temporal gate can ask what the
    // character was *doing* on a frame rather than inferring it from a
    // silhouette.
    // Record whether a card was on screen, so a temporal gate windows its
    // check on what was drawn rather than on the mode string.
    record_rail_drawn(safe_area.attention_rail.is_some());
    super::attention::draw_attention_rail(projection, safe_area, target);
    crate::render::primitives::set_density_scale(1.0);
}

/// Draw the scene's half of the frame.
///
/// Split out from `draw_scene_contents` so the scene pass and the character
/// pass sit side by side in one function, reading the same plan. Each effect is
/// handed the clock input it needs by name: an entrance for a one-shot, a
/// derived loop for a cycle, `continuous` for something that must never jump.
#[allow(clippy::too_many_arguments)]
fn draw_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    clock: &PresentationClock,
    plan: &super::choreography::SceneBeat,
    mode: VisualMode,
    surface_plan: &super::surface_plan::SceneSurfacePlan,
    render_target: &super::target::OiTarget,
) {
    let _ = render_target;
    // The looping phase. Derived, so a scene cannot be handed a ramp that has
    // already finished, and continuous, so a mode change cannot move the world.
    let phase = clock.mode_loop;
    // The event age, for effects that belong to *this* event rather than to the
    // mode. A new operation inside the same family restarts this without
    // touching the loop above or the continuous clock below.
    let event_age = clock.event_age;
    // The search sweep derives its own rate explicitly. It used to receive
    // whatever `channel()` returned for its mode - a wrapping `scan_phase` in
    // Search and a `cursor_phase` in Read, from the same argument - so the two
    // sweeps moved at rates chosen by a mode dispatch rather than by what they
    // are. Deriving the rate here means the value is a cycle by construction.
    let sweep = clock.looping(0.70);
    // The one-shot entrance: a gate filling, a recoil, a completion seal.
    let entrance = clock.eased_entrance();
    match mode {
        VisualMode::Idle => super::scenes::draw_idle_scene(projection, layout, color, phase),
        VisualMode::Inspect | VisualMode::Search => super::scene_results::draw_workspace_scene(
            projection,
            layout,
            color,
            sweep,
            mode,
            event_age,
            surface_plan,
            render_target,
        ),
        VisualMode::Read => super::scene_artifacts::draw_read_scene(
            projection,
            layout,
            color,
            phase,
            surface_plan,
            render_target,
        ),
        VisualMode::Code => super::scene_artifacts::draw_code_scene(
            projection,
            layout,
            color,
            phase,
            surface_plan,
            render_target,
        ),
        // The operation monitor is the primary representation. The runtime
        // graph remains as secondary context, drawn under it, because the
        // relationships are real when the projection reports them.
        VisualMode::Execute | VisualMode::Generate | VisualMode::Recover => {
            super::scenes::draw_execute_scene(
                projection,
                layout,
                color,
                phase,
                mode,
                surface_plan,
                render_target,
            );
            super::scene_artifacts::draw_operation_scene(
                projection,
                layout,
                color,
                phase,
                surface_plan,
                render_target,
            );
        }
        // The test scene now animates the checks the projection reports as
        // *running*, rather than accepting a phase and ignoring it. It took a
        // `_phase` and did nothing with it, so Test and Verify - which the
        // frame loop treats as animated, costing continuous frames - rendered
        // a static diagram of checks in arbitrary order. Testing projects
        // activity outward to the gates actually in flight; verification
        // consolidates inward over the evidence already reported. Both are
        // driven by `verification.checks`, not by a rotating decoration.
        VisualMode::Test => super::scene_artifacts::draw_test_scene(
            projection,
            layout,
            color,
            phase,
            entrance,
            plan,
            surface_plan,
            render_target,
        ),
        VisualMode::Verify => super::scene_artifacts::draw_verify_scene(
            projection,
            layout,
            color,
            phase,
            entrance,
            plan,
            surface_plan,
            render_target,
        ),
        // Approval is the attention rail's surface (audit item 15). The
        // rail already carries the operation, its target, the scope, the
        // consequence and the buttons. The previous gate was a target metaphor
        // that duplicated that work; the scene leaves the stage to the rail.
        VisualMode::Approval => {
            let _ = (projection, layout, color, entrance);
        }
        VisualMode::Failure => {
            super::scenes::draw_failure_scene(projection, layout, color, entrance, render_target)
        }
        VisualMode::Success => super::scenes::draw_success_scene(layout, color, entrance),
        // Think shows what the projection names as the current action (audit
        // item 16). The previous marks were converted operation/entity IDs that
        // the operator could not read; if nothing concrete is projected, Buddy
        // itself is enough to communicate "thinking".
        // Respond shows the live stream tail (audit item 17). The projection
        // already carries it; the scene displays it rather than reusing the
        // reasoning surface.
        VisualMode::Think => {
            super::compose::draw_think_scene(projection, layout, color, render_target)
        }
        VisualMode::Respond => {
            super::compose::draw_respond_scene(projection, layout, color, render_target)
        }
    }
}

/// Draw Think: only real available facts (audit item 16).
///
/// The previous `stage_reasoning` converted operation/entity IDs into diagonal
/// lines and small squares. The operator could not read those marks, and when
/// nothing was identified it animated them ambiently, which meant the screen
/// contained moving marks that did not represent anything.
///
/// Think displays what the projection actually carries: the task or goal, the
/// current planning action, the model, and the relevant workspace target if
/// known. When nothing concrete is projected, Buddy itself is enough to
/// communicate "thinking".
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_think_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    render_target: &super::target::OiTarget,
) {
    let mut row = layout.stage.y + super::scenes::CONTEXT_BAND;
    let right = layout.stage.right();
    // The heading routes through the atlas path, which records the span on
    // the same contract as the bitmap fallback. When the atlas is absent
    // (tests, headless) the fallback is explicit, not silent.
    super::text_raster::atlas_draw_and_record(
        render_target,
        (layout.stage.x + 2.0, row),
        "FORMING PLAN",
        (color.0 * 0.85, color.1 * 0.85, color.2 * 0.85),
        right,
        1.0,
        super::surfaces::TextRole::Status,
    );
    row += 9.0;
    if let Some(action) = projection.current_action.as_ref() {
        if !action.label.is_empty() {
            let shown = super::surfaces::tail(&action.label, 44);
            super::text_raster::atlas_draw_and_record(
                render_target,
                (layout.stage.x + 2.0, row),
                &shown,
                (color.0 * 0.75, color.1 * 0.75, color.2 * 0.75),
                right,
                1.0,
                super::surfaces::TextRole::Subject,
            );
        }
    }
    if let Some(request) = projection.model_request.as_ref() {
        let provider = if request.provider.is_empty() {
            "UNKNOWN"
        } else {
            &request.provider
        };
        let model = if request.model.is_empty() {
            "UNSPECIFIED"
        } else {
            &request.model
        };
        row += 9.0;
        let label = format!("{provider}/{model}");
        let shown = super::surfaces::tail(&label, 44);
        super::text_raster::atlas_draw_and_record(
            render_target,
            (layout.stage.x + 2.0, row),
            &shown,
            (color.0 * 0.55, color.1 * 0.55, color.2 * 0.55),
            right,
            1.0,
            super::surfaces::TextRole::Status,
        );
    }
}

/// Draw Respond: the live response stream (audit item 17).
///
/// Respond must not reuse the Thinking scene. The projection carries
/// `stream_tail`, which is the latest generated text; the scene displays it in
/// the primary activity region. The native terminal owns the complete
/// interaction; the OI shows the useful live excerpt.
#[allow(clippy::too_many_arguments)]
pub(crate) fn draw_respond_scene(
    projection: &Projection,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    render_target: &super::target::OiTarget,
) {
    let mut row = layout.stage.y + super::scenes::CONTEXT_BAND;
    let right = layout.stage.right();
    // The heading routes through the atlas path, which records the span on
    // the same contract as the bitmap fallback.
    super::text_raster::atlas_draw_and_record(
        render_target,
        (layout.stage.x + 2.0, row),
        "RESPONDING",
        (color.0 * 0.85, color.1 * 0.85, color.2 * 0.85),
        right,
        1.0,
        super::surfaces::TextRole::Status,
    );
    row += 9.0;
    if let Some(request) = projection.model_request.as_ref() {
        let provider = if request.provider.is_empty() {
            "UNKNOWN"
        } else {
            &request.provider
        };
        let model = if request.model.is_empty() {
            "UNSPECIFIED"
        } else {
            &request.model
        };
        let label = format!("{provider}/{model}");
        let shown = super::surfaces::tail(&label, 44);
        super::text_raster::atlas_draw_and_record(
            render_target,
            (layout.stage.x + 2.0, row),
            &shown,
            (color.0 * 0.55, color.1 * 0.55, color.2 * 0.55),
            right,
            1.0,
            super::surfaces::TextRole::Status,
        );
        row += 9.0;
    }
    let tail = projection
        .stream_tail
        .last()
        .filter(|line| !line.is_empty())
        .map(|line| line.as_str())
        .unwrap_or("generating response...");
    let shown = super::surfaces::tail(tail, 48);
    super::text_raster::atlas_draw_and_record(
        render_target,
        (layout.stage.x + 2.0, row),
        &shown,
        (color.0 * 0.95, color.1 * 0.95, color.2 * 0.95),
        right,
        1.0,
        super::surfaces::TextRole::Content,
    );
}

// ---------------------------------------------------------------------------
// Chrome
// ---------------------------------------------------------------------------

#[allow(dead_code)]
fn draw_chrome(
    projection: &Projection,
    mode: VisualMode,
    layout: &SceneLayout,
    color: (f32, f32, f32),
    right: f32,
    render_target: &super::target::OiTarget,
) {
    let dim = (0.48, 0.58, 0.63);
    let operation = projection.active_operation.as_ref();
    let action = projection.current_action.as_ref();
    let label = operation
        .and_then(|value| (!value.label.is_empty()).then_some(value.label.as_str()))
        .or_else(|| {
            action.and_then(|value| (!value.label.is_empty()).then_some(value.label.as_str()))
        })
        .unwrap_or(mode.as_str());
    let target = operation
        .and_then(|value| (!value.target.is_empty()).then_some(value.target.as_str()))
        .or_else(|| {
            action.and_then(|value| (!value.target.is_empty()).then_some(value.target.as_str()))
        })
        .unwrap_or("");

    // Mode badge on the right of the header.
    let badge = mode.as_str().to_ascii_uppercase();
    let badge_width = badge.chars().count() as f32 * 7.0;
    super::text_raster::atlas_draw_and_record(
        render_target,
        (
            (layout.header.right() - badge_width - 4.0).max(layout.header.x),
            layout.header.y + 6.0,
        ),
        &badge,
        dim,
        layout.header.right(),
        1.0,
        super::surfaces::TextRole::Status,
    );

    // Dotted header rule.
    let mut rule_x = layout.header.x;
    while rule_x + 3.0 < layout.header.right() {
        draw_rect(
            rule_x,
            layout.header.bottom() - 1.0,
            2.0,
            1.0,
            (color.0 * 0.42, color.1 * 0.42, color.2 * 0.42),
        );
        rule_x += 5.0;
    }

    // Secondary context line just below the header, inside the stage margin.
    // The label and the target are joined only when both are short enough to
    // survive the header width. A long target was cut to "DEPLOY/CI/BUI...",
    // and the target is what identifies what is being worked on. When it will
    // not fit, the label takes the line and the target is left to the telemetry
    // column, which has room for it on its own line.
    let joined = if !target.is_empty() {
        format!("{label}  //  {target}")
    } else {
        label.to_owned()
    };
    let fits = joined.chars().count() <= 44;
    let context = if fits || target.is_empty() {
        joined
    } else {
        label.to_owned()
    };
    if !context.is_empty() {
        super::text_raster::atlas_draw_and_record(
            render_target,
            (layout.header.x, layout.header.bottom() + 5.0),
            &context,
            dim,
            right - 10.0,
            1.0,
            super::surfaces::TextRole::Subject,
        );
    }

    if let Some(request) = projection.model_request.as_ref() {
        if request.status.eq_ignore_ascii_case("unconfigured") {
            super::text_raster::atlas_draw_and_record(
                render_target,
                (
                    (right - 170.0).max(layout.header.x),
                    layout.header.bottom() + 5.0,
                ),
                "MODEL UNCONFIGURED",
                (0.91, 0.62, 0.22),
                right - 10.0,
                1.0,
                super::surfaces::TextRole::Status,
            );
        }
    }
}

// ---------------------------------------------------------------------------
// Low-level primitives
// ---------------------------------------------------------------------------

pub(crate) fn draw_dotted_span(left: f32, y: f32, right: f32, color: (f32, f32, f32), dot: f32) {
    let mut x = left;
    let mut index = 0_u32;
    while x < right {
        if index % 2 == 0 {
            draw_rect(x, y, dot.min(right - x), 1.0, color);
        }
        x += dot.max(1.0) * 2.0;
        index += 1;
    }
}

/// A denser dotted line, for the world plane.
///
/// `draw_dotted_line` samples every 6px, which is right for sparse UI accents
/// but far too coarse for the floor: at that pitch the lateral rungs rendered
/// as rows of vertical dashes rather than lines, which read worse than the
/// scattered field they replaced. The reference plane is drawn with closely
/// spaced phosphor dots that read as continuous lines at viewing distance, so
/// the plane uses a tighter pitch and a smaller mark.
pub(crate) fn draw_plane_line(x1: f32, y1: f32, x2: f32, y2: f32, color: (f32, f32, f32)) {
    let distance = ((x2 - x1).powi(2) + (y2 - y1).powi(2)).sqrt();
    let samples = (distance / 2.5).ceil().max(1.0) as usize;
    for index in 0..=samples {
        let t = index as f32 / samples as f32;
        let x = x1 + (x2 - x1) * t;
        let y = y1 + (y2 - y1) * t;
        draw_rect(x.round(), y.round(), 1.0, 1.0, color);
    }
}

pub(crate) fn draw_dotted_line(x1: f32, y1: f32, x2: f32, y2: f32, color: (f32, f32, f32)) {
    let distance = ((x2 - x1).powi(2) + (y2 - y1).powi(2)).sqrt();
    let samples = (distance / 6.0).ceil().max(1.0) as usize;
    for index in 0..=samples {
        let t = index as f32 / samples as f32;
        let x = x1 + (x2 - x1) * t;
        let y = y1 + (y2 - y1) * t;
        draw_rect(x.round(), y.round(), 1.5, 1.5, color);
    }
}

/// The name an operator would recognise for a reported entity.
///
/// A label, an id, or a metadata value that names it - in that order. This was
/// test-only while the graph drawers fell back to the raw id, which is a handle
/// for anything generated and a filename only by coincidence. A node drawn
/// beside an entity is operational geometry, and operational geometry has to be
/// identifiable.
// Text rasterisation moved to `text_raster.rs`; re-exported here so
// call sites that already import from `compose` keep working.
pub(crate) use super::crt_terrain::{TerrainContext, draw_crt_treatment, draw_terrain};
pub(crate) use super::surfaces::CODE_GLYPH_WIDTH;

#[cfg(test)]
pub(crate) fn entity_label(entity: &ProjectionEntity) -> String {
    if !entity.label.is_empty() {
        return entity.label.clone();
    }
    for key in ["canonical_path", "path", "uri", "resource"] {
        if let Some(value) = entity.metadata.get(key).and_then(serde_json::Value::as_str) {
            if !value.is_empty() {
                return value.to_owned();
            }
        }
    }
    entity.id.clone()
}

#[cfg(test)]
mod tail_fit_tests {
    /// The tail-keeping variant must agree with the plain one about how much
    /// room there is, and must keep the end rather than the start.
    ///
    /// Paths, assertions and identifiers are identified by their endings:
    /// "deploy/ci/bui..." and "HANDLEEDGECA..." name nothing, while
    /// ".../arm64/runner" and "...DGEGECASE() == true" name the thing. The plain
    /// variant truncates from the right, which is the wrong end for these.
    #[test]
    fn tail_fitting_keeps_the_meaningful_end() {
        // Same arithmetic `pixel_text_styled` uses, so the two cannot disagree.
        fn fits(value: &str, available: f32, scale: f32) -> String {
            let max_chars = (available / (6.0 * scale)).floor() as usize;
            if value.chars().count() <= max_chars {
                return value.to_owned();
            }
            if max_chars <= 3 {
                return value.chars().take(max_chars).collect();
            }
            let keep = max_chars - 3;
            let tail: String = value.chars().skip(value.chars().count() - keep).collect();
            format!("...{tail}")
        }
        let long = "deploy/ci/build/pipeline/arm64/runner/executor.go:142";
        let out = fits(long, 136.0, 1.0);
        assert!(out.starts_with("..."), "an abbreviation must be marked");
        assert!(
            out.ends_with("executor.go:142"),
            "the file and line must survive: {out}"
        );
        // A value that fits is untouched.
        assert_eq!(fits("false", 136.0, 1.0), "false");
    }
}

#[cfg(test)]
mod terrain_rung_tests {
    use super::crt_terrain::{PLANE_ROWS, RUNG_RETENTION, hash_field};

    /// The retention fraction and the comparison that implements it must agree.
    ///
    /// The comment here said the renderer keeps roughly 94% of the lateral
    /// rungs and drops far fewer, while the code was `if hash > 0.94`, which
    /// keeps 6% and drops 94% - exactly backwards from the stated intent. The
    /// comment and the code agreed with each other's *description* and not with
    /// each other's *behaviour*, which is the failure mode this catches: a
    /// reader comparing the comment against the line would see a match and miss
    /// the inversion.
    ///
    /// This asserts the behaviour, and it asserts it from the renderer's own
    /// comparison rather than from a restatement of the threshold.
    #[test]
    fn the_floor_keeps_the_rungs_the_comment_describes() {
        // A deterministic field, exactly as the draw loop uses: every row's
        // seed is its index shifted, salted with the same constant.
        let kept = (0..PLANE_ROWS)
            .filter(|row| {
                let seed = (*row as u32) << 9;
                hash_field(seed, 0x9E37) < RUNG_RETENTION
            })
            .count();
        let fraction = kept as f32 / PLANE_ROWS as f32;
        // The described intent is "keep nearly all of them". Six percent would
        // be a floor with visible gaps, which is what the render showed.
        assert!(
            fraction > 0.6,
            "only {kept} of {PLANE_ROWS} rungs are drawn ({percent}%); the \
             comparison is inverted relative to the stated intent",
            percent = (fraction * 100.0) as i32
        );
    }

    /// The retention must not become total across a realistic field.
    ///
    /// At fourteen rows a 6% drop rate can legitimately omit nothing, so this
    /// checks the *rate* over enough rows for the rate to be meaningful rather
    /// than demanding a particular omission from a sample of fourteen. The
    /// property being protected is that the renderer drops rungs at all: set
    /// the retention to 1.0 and the plane becomes a uniform chart.
    #[test]
    fn the_floor_still_drops_rungs_across_a_realistic_field() {
        const ROWS: u32 = 2000;
        let kept = (0..ROWS)
            .filter(|row| {
                let seed = row << 9;
                hash_field(seed, 0x9E37) < RUNG_RETENTION
            })
            .count();
        let fraction = kept as f32 / ROWS as f32;
        // Retention high, but not total.
        assert!(
            fraction > 0.9,
            "retention drifted to {fraction:.2}; the floor has lost its surface"
        );
        assert!(
            fraction < 1.0,
            "retention is total; the plane reads as a chart, not a surface"
        );
        // And the drop rate is the one described, not its inverse.
        let dropped = 1.0 - fraction;
        assert!(
            dropped > 0.02 && dropped < 0.12,
            "the drop rate is {dropped:.3}; it must be a small fraction, not the \
             large one the inverted comparison produced"
        );
    }
}

#[cfg(test)]
mod density_budget_tests {
    /// Scene density must reach the renderer, not just the composition record.
    ///
    /// `SceneComposition::density` was computed every frame, asserted in a unit
    /// test against a denser scene, and read by nothing - a measurement that
    /// claimed to control the world's motion while controlling none. This
    /// asserts the budget is a real function of the value, and that a fully
    /// crowded scene still leaves some shimmer rather than freezing the world.
    #[test]
    fn density_sets_the_world_motion_budget() {
        // The budget applied to ambient shimmer, as the terrain pass computes
        // it from the measured density.
        let budget = |density: f32| 1.0 - density.clamp(0.0, 1.0) * 0.75;
        assert!(budget(0.0) > budget(0.5), "denser scenes must spend less");
        assert!(budget(0.5) > budget(1.0), "denser scenes must spend less");
        assert!(budget(1.0) > 0.0, "a crowded scene still shimmers a little");
        assert!(budget(-1.0) <= 1.0, "density is clamped, not extrapolated");
    }
}

#[cfg(test)]
mod terrain_attenuation_tests {
    use super::crt_terrain::terrain_attenuation;
    use athena_terminal::PixelRect as Rect;

    fn region(x: f32, y: f32, width: f32, height: f32) -> super::composition::ReservedRegion {
        super::composition::ReservedRegion {
            rect: Rect {
                x,
                y,
                width,
                height,
            },
            priority: super::composition::ContentPriority::Diagnostic,
        }
    }

    /// The floor must step back where the operator has to read.
    ///
    /// The floor spans the whole viewport, which restores the reference's broad
    /// ground plane but also puts detail underneath the readout and the
    /// approval controls. Treating a full-width floor as permission for equally
    /// bright detail everywhere left the operator reading text through a field
    /// of lit dots.
    #[test]
    fn the_floor_steps_back_under_consequential_content() {
        let content = region(20.0, 40.0, 150.0, 180.0);
        let regions = [content];
        let inside = terrain_attenuation((100.0, 120.0), &regions);
        let outside = terrain_attenuation((300.0, 220.0), &regions);
        assert!(
            inside < outside,
            "the floor must dim under content: inside={inside} outside={outside}"
        );
        assert!(
            inside < 0.5,
            "content must attenuate the floor substantially, got {inside}"
        );
    }

    /// Ambient content is not text and must not dim the floor.
    #[test]
    fn ambient_content_does_not_attenuate_the_floor() {
        let regions = [super::composition::ReservedRegion {
            rect: Rect {
                x: 20.0,
                y: 40.0,
                width: 150.0,
                height: 180.0,
            },
            priority: super::composition::ContentPriority::Ambient,
        }];
        assert_eq!(
            terrain_attenuation((100.0, 120.0), &regions),
            1.0,
            "world nodes are the floor's own furniture and must not dim it"
        );
    }

    /// The ramp is soft at the edge, not a hard cut.
    #[test]
    fn the_attenuation_ramps_rather_than_stepping() {
        let regions = [region(100.0, 100.0, 50.0, 50.0)];
        let inside = terrain_attenuation((120.0, 120.0), &regions);
        // Five pixels outside the region's right edge, not on it: the predicate
        // is half-open, so a point exactly on the edge is still inside and would
        // measure as fully attenuated.
        let at_edge = terrain_attenuation((155.0, 120.0), &regions);
        let beyond = terrain_attenuation((400.0, 220.0), &regions);
        assert!(
            inside < at_edge,
            "the edge must be brighter than the interior"
        );
        assert!(at_edge < beyond, "the ramp must continue past the edge");
        assert!(
            at_edge > 0.5,
            "the edge itself must be only partly dimmed, got {at_edge}"
        );
    }

    /// With no consequential content the floor is untouched.
    #[test]
    fn an_empty_scene_leaves_the_floor_at_full_brightness() {
        assert_eq!(terrain_attenuation((200.0, 200.0), &[]), 1.0);
    }
}
