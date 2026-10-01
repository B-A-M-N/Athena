//! Frame cadence and presentation ownership for the X11 window runtime.

use super::*;

pub(crate) struct FrameDrawContext<'a> {
    pub(crate) display: *mut Display,
    pub(crate) width: i32,
    pub(crate) height: i32,
    pub(crate) core: &'a mut NativeTerminalCore,
    pub(crate) projection: &'a mut Projection,
    pub(crate) selection: Option<((usize, usize), (usize, usize))>,
    pub(crate) text: &'a TextRenderer,
    pub(crate) focused: bool,
    pub(crate) input_buffer: &'a InputBuffer,
    pub(crate) options: &'a RendererOptions,
    pub(crate) presentation: PresentationSettings,
    pub(crate) stencil_available: bool,
    pub(crate) oi_target: &'a crate::render::oi::OiTarget,
    pub(crate) chassis_material: &'a crate::render::chassis::ChassisMaterial,
    pub(crate) presentation_surface: &'a mut crate::platform::PresentationSurface,
    pub(crate) metrics: UiFontMetrics,
    pub(crate) dirty: DirtyDomains,
    pub(crate) activity_dirty: bool,
}

pub(crate) struct FrameDrawResult {
    pub(crate) request_another_frame: bool,
}

pub(crate) struct FrameRuntime {
    presentation_clock: PresentationClock,
    last_frame_delta_ms: u32,
    benchmark_limit: Option<u64>,
    benchmark_done: bool,
    oi_dumped: bool,
    render_started: Instant,
    cpu_started: Option<f64>,
    last_draw: Option<Instant>,
    redraws: u64,
    initial_redraws: u64,
    event_redraws: u64,
    idle_redraws: u64,
    presented_frame_sequence: u64,
}

impl FrameRuntime {
    pub(crate) fn from_options(options: &RendererOptions) -> Result<Self, String> {
        Ok(Self {
            presentation_clock: PresentationClock::from_environment()?,
            last_frame_delta_ms: 0,
            benchmark_limit: options.benchmark_frames,
            benchmark_done: false,
            oi_dumped: false,
            render_started: Instant::now(),
            cpu_started: process_cpu_seconds(),
            last_draw: None,
            redraws: 0,
            initial_redraws: 0,
            event_redraws: 0,
            idle_redraws: 0,
            presented_frame_sequence: 0,
        })
    }

    pub(crate) fn last_draw(&self) -> Option<Instant> {
        self.last_draw
    }

    pub(crate) fn benchmark_done(&self) -> bool {
        self.benchmark_done
    }

    pub(crate) fn draw_if_ready(
        &mut self,
        now: Instant,
        context: FrameDrawContext<'_>,
    ) -> Option<FrameDrawResult> {
        let draw_ready = self
            .last_draw
            .map(|last| now.duration_since(last) >= crate::platform::active_frame_interval())
            .unwrap_or(true);
        if !(context.dirty.full || context.dirty.terminal || context.dirty.oi_motion) || !draw_ready
        {
            return None;
        }

        let presentation_time = self
            .presentation_clock
            .seconds_at_frame(self.presented_frame_sequence);
        // The frame's real delta: the configured fixed step for deterministic
        // captures, otherwise the measured gap since the previous presented
        // frame. A nominal 16 ms cadence that actually delivers 48 ms after a
        // compositor stall must advance choreography by 48 ms, or the
        // character visibly slows under load instead of staying time-correct.
        let frame_delta = self
            .presentation_clock
            .fixed_step_seconds
            .unwrap_or_else(|| {
                self.last_draw
                    .map(|last| now.duration_since(last).as_secs_f32())
                    .unwrap_or_else(|| crate::platform::active_frame_interval().as_secs_f32())
            })
            .clamp(0.0, 0.25);
        let animated = context.options.animations && !context.options.reduced_motion;
        if animated {
            // The projection's own clocks advance whether or not a given mode
            // is still asking for frames. That is deliberate: `is_animated` now
            // means "this mode still has motion to show", and a mode that has
            // settled stops requesting frames - but a settled entrance must
            // *complete*, not freeze part-way, so its clock has to keep
            // counting while the mode is on screen. Advancing unconditionally
            // also means a mode that has just settled reports the truth the
            // next time it is asked about.
            context.projection.advance_animation(frame_delta);
            // The mode and the event are observed here, once per presented
            // frame, because this is the only place that knows a frame is
            // actually being drawn. A mode that begins late in an ongoing
            // family therefore starts its own entrance from zero rather than
            // inheriting the family's age - which is what made a late-entering
            // approval declare itself unanimated on its first frame and never
            // fill its gate.
            let mode = crate::VisualMode::from_projection(context.projection);
            let event = crate::render::oi::choreography::event_id(context.projection, mode);
            context.projection.animation.observe_moment(mode, event);
        }
        // One timeline, resolved once, handed to the whole frame.
        //
        // The frame previously received two different notions of time: a
        // monotonic `motion_time` for the character's position and an
        // `effect_phase` for everything else, whose units changed with the
        // visual mode. The result was a discontinuity at every mode change
        // that no still frame can show and that the existing gates cannot see -
        // position stayed smooth because it followed a different clock, while
        // the body and the scene jumped because theirs had just changed
        // meaning.
        let mut clock = crate::render::timeline::PresentationClock::resolve(
            context.projection,
            presentation_time,
            animated,
        );
        clock.delta = frame_delta;
        crate::render::frame::draw_frame(crate::render::frame::FrameContext {
            width: context.width,
            height: context.height,
            core: context.core,
            projection: context.projection,
            selection: context.selection,
            text: context.text,
            focused: context.focused,
            input_buffer: context.input_buffer,
            options: context.options,
            presentation: context.presentation,
            stencil_available: context.stencil_available,
            oi_target: context.oi_target,
            chassis_material: context.chassis_material,
            dirty: context.dirty,
            clock,
        });
        let geometry = FrameGeometry::for_window(context.width, context.height, context.metrics);
        let mut present_regions = Vec::with_capacity(2);
        if context.dirty.full {
            present_regions.push(PixelRect {
                x: 0.0,
                y: 0.0,
                width: context.width as f32,
                height: context.height as f32,
            });
        } else {
            if context.dirty.terminal {
                present_regions.push(geometry.operator_inner);
            }
            if context.dirty.oi_motion {
                present_regions.push(geometry.oi_inner);
            }
        }
        context
            .presentation_surface
            .present_regions(&present_regions);
        crate::render::frame::draw_text_layer(crate::render::frame::TextLayerContext {
            display: context.display,
            width: context.width,
            height: context.height,
            core: context.core,
            projection: context.projection,
            text: context.text,
            focused: context.focused,
            input_buffer: context.input_buffer,
            options: context.options,
            dirty: context.dirty,
        });

        let capture_sync_configured = env::var("ATHENA_NATIVE_PRESENTATION_SYNC").is_ok()
            || env::var("ATHENA_NATIVE_LAYOUT_DUMP").is_ok()
            || env::var("ATHENA_NATIVE_OI_DUMP").is_ok();
        if capture_sync_configured {
            unsafe { XSync(context.display, 0) };
        }
        self.presented_frame_sequence = self.presented_frame_sequence.saturating_add(1);
        write_presentation_sync(
            self.presented_frame_sequence,
            context.width,
            context.height,
            context.projection,
            self.last_frame_delta_ms,
        );
        // Temporal sampling: a one-shot dump cannot show motion, because it
        // latches the first frame past the bridge gate. Judging cadence,
        // packet travel and transition timing needs successive frames of the
        // same running scene, so a series prefix writes one numbered file per
        // presented frame. It is opt-in and additive: with no series prefix the
        // single-dump golden path is unchanged.
        // Record where the character was drawn, so a temporal gate reads the
        // trajectory instead of inferring it from pixels. Independent of the
        // framebuffer series: one records the path, the other the images.
        crate::platform::telemetry::record_buddy_trajectory(
            self.presented_frame_sequence,
            context.projection,
            self.last_frame_delta_ms,
        );
        if let Ok(prefix) = env::var("ATHENA_NATIVE_OI_SERIES") {
            let ready = context.options.cabinet_only || context.projection.last_frame_sequence > 0;
            if ready {
                let path = format!("{prefix}-{:04}.png", self.presented_frame_sequence);
                if let Err(error) = crate::render::oi::dump_framebuffer(context.oi_target, &path) {
                    eprintln!("could not write OI series frame: {error}");
                }
            }
        }
        if !self.oi_dumped {
            if let Ok(path) = env::var("ATHENA_NATIVE_OI_DUMP") {
                // Dump only once a bridge frame has actually been *applied*.
                // The earlier gate tested `bridge_status`, but `Projection::apply`
                // sets that field in the same call that installs the frame, so
                // the condition was already true while the scene still held the
                // previous contents. Every capture was the pre-bridge default.
                // `last_frame_sequence` only advances once a frame lands.
                let ready =
                    context.options.cabinet_only || context.projection.last_frame_sequence > 0;
                if ready {
                    if let Err(error) =
                        crate::render::oi::dump_framebuffer(context.oi_target, &path)
                    {
                        eprintln!("could not write OI framebuffer dump: {error}");
                    }
                    self.oi_dumped = true;
                }
            }
        }
        self.redraws += 1;
        if self.last_draw.is_none() {
            self.initial_redraws += 1;
        } else if context.activity_dirty {
            self.event_redraws += 1;
        } else {
            self.idle_redraws += 1;
        }
        self.last_draw = Some(now);
        self.last_frame_delta_ms = (frame_delta * 1000.0).round() as u32;

        // Ask for another frame while the timeline says the frame is still
        // moving.
        //
        // This is what makes a bounded one-shot actually complete. The Success
        // scene's completion pulse was driven by a clock that was reset entering
        // the mode and never advanced, because nothing requested the frames
        // that would advance it - so the pulse was frozen at its initial value
        // for as long as the mode was on screen and the completion never
        // visibly happened. The loop asks; the timeline decides.
        let settling = clock.wants_frames;
        let request_another_frame = if let Some(limit) = self.benchmark_limit {
            if self.redraws >= limit {
                self.benchmark_done = true;
                false
            } else {
                true
            }
        } else {
            settling
        };
        Some(FrameDrawResult {
            request_another_frame,
        })
    }

    pub(crate) fn finish(&mut self, steady_elapsed_seconds: f64, steady_cpu_seconds: f64) {
        write_render_stats(crate::platform::RenderStatsContext {
            started: &self.render_started,
            cpu_started: self.cpu_started,
            steady_elapsed_seconds,
            steady_cpu_seconds,
            counters: crate::platform::RenderCounters {
                redraws: self.redraws,
                initial_redraws: self.initial_redraws,
                event_redraws: self.event_redraws,
                idle_redraws: self.idle_redraws,
                presented_frame_sequence: self.presented_frame_sequence,
                last_frame_delta_ms: self.last_frame_delta_ms,
            },
        });
    }
}
