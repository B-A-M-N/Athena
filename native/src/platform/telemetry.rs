use std::env;
use std::time::Instant;

use crate::Projection;

pub(crate) fn process_cpu_seconds() -> Option<f64> {
    let mut usage = unsafe { std::mem::zeroed::<libc::rusage>() };
    if unsafe { libc::getrusage(libc::RUSAGE_SELF, &mut usage) } != 0 {
        return None;
    }
    Some(
        usage.ru_utime.tv_sec as f64
            + usage.ru_utime.tv_usec as f64 / 1_000_000.0
            + usage.ru_stime.tv_sec as f64
            + usage.ru_stime.tv_usec as f64 / 1_000_000.0,
    )
}

#[derive(Clone, Copy)]
pub(crate) struct RenderStatsContext<'a> {
    pub(crate) started: &'a Instant,
    pub(crate) cpu_started: Option<f64>,
    pub(crate) steady_elapsed_seconds: f64,
    pub(crate) steady_cpu_seconds: f64,
    pub(crate) counters: RenderCounters,
}

#[derive(Clone, Copy, Default)]
pub(crate) struct RenderCounters {
    pub(crate) redraws: u64,
    pub(crate) initial_redraws: u64,
    pub(crate) event_redraws: u64,
    pub(crate) idle_redraws: u64,
    pub(crate) presented_frame_sequence: u64,
    /// The last frame's real presentation delta in milliseconds. Published so
    /// the presented-frame cadence gate can reject a 100 ms flipbook without
    /// inferring cadence from a frame count and an assumed interval.
    pub(crate) last_frame_delta_ms: u32,
}

pub(crate) fn write_render_stats(context: RenderStatsContext<'_>) {
    let Ok(path) = env::var("ATHENA_NATIVE_RENDER_STATS") else {
        return;
    };
    let elapsed_seconds = context.started.elapsed().as_secs_f64();
    let cpu_seconds = process_cpu_seconds()
        .zip(context.cpu_started)
        .map(|(end, start)| end - start);
    let value = serde_json::json!({
        "elapsed_seconds": elapsed_seconds,
        "redraws": context.counters.redraws,
        "initial_redraws": context.counters.initial_redraws,
        "event_redraws": context.counters.event_redraws,
        "idle_redraws": context.counters.idle_redraws,
        "presented_frame_sequence": context.counters.presented_frame_sequence,
        "last_frame_delta_ms": context.counters.last_frame_delta_ms,
        "cpu_seconds": cpu_seconds,
        "steady_elapsed_seconds": context.steady_elapsed_seconds,
        "steady_cpu_seconds": context.steady_cpu_seconds,
    });
    let _ = std::fs::write(path, value.to_string());
}

pub(crate) fn write_presentation_sync(
    sequence: u64,
    width: i32,
    height: i32,
    projection: &Projection,
    last_frame_delta_ms: u32,
) {
    let Ok(path) = env::var("ATHENA_NATIVE_PRESENTATION_SYNC") else {
        return;
    };
    let value = serde_json::json!({
        "presented_frame_sequence": sequence,
        "width": width,
        "height": height,
        "status": projection.status.as_str(),
        "semantic_state": projection.semantic_state.as_str(),
        "current_action_kind": projection.current_action.as_ref().map(|action| action.kind.as_str()),
        "bridge_status": projection.bridge_status.as_str(),
        "bridge_generation": projection.bridge_generation,
        "last_frame_sequence": projection.last_frame_sequence,
        "last_frame_age_ms": projection.last_frame_age_ms(),
        "stale": projection.stale,
        "last_frame_delta_ms": last_frame_delta_ms,
    });
    // The character's rendered position, so a temporal check can read the
    // trajectory instead of inferring it from pixels.
    //
    // A frame series shows what moved, but recovering *what* moved from an
    // image means guessing at colour thresholds, and a threshold that is right
    // for one character and floor is wrong for the next. The renderer already
    // knows the position it drew; publishing it makes the trajectory
    // measurable without a heuristic, and costs one number per presented frame.
    let mut value = value;
    // The character's drawn position, so a temporal check reads the trajectory
    // instead of inferring it from pixels. Recovering it from an image means
    // guessing a brightness threshold, and a threshold right for one character
    // and floor is wrong for the next; the renderer already knows the value.
    if let Some((x, y)) = crate::render::oi::presented_buddy() {
        if let Some(object) = value.as_object_mut() {
            object.insert(
                "buddy_position".to_owned(),
                serde_json::json!([round_to(x), round_to(y)]),
            );
        }
    }
    let path = std::path::PathBuf::from(path);
    let Some(file_name) = path.file_name().and_then(|name| name.to_str()) else {
        return;
    };
    let temporary = path.with_file_name(format!(".{file_name}.tmp"));
    if let Err(error) = std::fs::write(&temporary, value.to_string()) {
        eprintln!("could not write native presentation sync: {error}");
        return;
    }
    if let Err(error) = std::fs::rename(&temporary, &path) {
        eprintln!("could not publish native presentation sync: {error}");
        let _ = std::fs::remove_file(temporary);
    }
}

/// Scene pixels are sub-pixel; a published value is rounded to what was drawn.
///
/// The result is quantised *and* re-parsed as f64. Rounding alone is not
/// enough: a value that round-trips through JSON carries f32's shortest
/// representation, so a scale chosen as `0.54` was published as
/// `0.5400000214576721`. Harmless to read, but a trap for anything that
/// compares the published value to the constant it expects - a gate asserting
/// "the composition chose 0.54" would fail against a number that *is* 0.54,
/// having arrived there through a f32. The re-parse makes the published number
/// the decimal the code actually wrote.
fn round_to(value: f32) -> f64 {
    // Two decimals for positions, which are sub-pixel; the same helper carries
    // the scale, and a scale is also only ever meaningful to two places.
    let text = format!("{:.2}", value);
    text.parse::<f64>().unwrap_or(f64::from(value))
}

/// Record the character's drawn position for this frame, when asked.
///
/// Independent of the presentation sync file. The two answer different
/// questions - "where is it now" and "where has it been" - and a gate that
/// wants the second should not have to enable the first.
pub(crate) fn record_buddy_trajectory(
    sequence: u64,
    projection: &Projection,
    last_frame_delta_ms: u32,
) {
    let Ok(log_path) = env::var("ATHENA_NATIVE_BUDDY_TRAJECTORY") else {
        return;
    };
    let Some((x, y)) = crate::render::oi::presented_buddy() else {
        return;
    };
    // What the character was *doing* on this frame, as the renderer decided
    // it. The three existing trajectory gates validate placement and collision
    // - position, scale metadata, rail overlap, telemetry overlap - and every
    // one of them would pass against a character that was a six-frame jerky
    // flipbook. None of them can see motion, because none of them read
    // anything that describes it.
    //
    // These are the renderer's own decisions, published, so a temporal gate can
    // assert on the animation rather than inferring it from pixels. The rule
    // the existing gates established applies here too: a gate must never
    // infer what the renderer did when the renderer can be asked.
    let pose = crate::render::oi::presented_pose();
    let mut line = serde_json::json!({
        "sequence": sequence,
        "x": round_to(x),
        "y": round_to(y),
        "last_frame_delta_ms": last_frame_delta_ms,
        "mode": projection.semantic_state.as_str(),
        "bridge": projection.bridge_status.as_str(),
        // Whether the rail was on screen this frame, as the renderer knows it -
        // not as the mode string implies. A temporal gate that windows its
        // card check on the mode tests frames that have no card, and reports
        // collisions that cannot exist.
        "rail": crate::render::oi::rail_was_drawn(),
        // The scale the character was *actually drawn* at - the value handed
        // to the draw routine, not a recomputation of what the composition
        // chose. The previous recorder published `placement.scale()` while the
        // draw path was never given a scale at all, so the trajectory gate
        // constructed a compact collision box from metadata the framebuffer was
        // not honouring, and could certify a condition the pixels did not
        // satisfy.
        "scale": round_to(crate::render::oi::presented_scale()),
        // The character's own measured half-extent, as the renderer resolved
        // it this frame. A gate that hardcodes a size goes stale the moment
        // the renderer's geometry changes, and then it tests a box the pixels
        // were never drawn in.
        "half_width": round_to(crate::render::oi::presentation_telemetry::presented_extent().0),
        "half_height": round_to(crate::render::oi::presentation_telemetry::presented_extent().1),
        // The readout column's right edge this frame, so the gate tests the
        // column the layout actually drew rather than a stale width.
        "telemetry_right": round_to(crate::render::oi::presentation_telemetry::presented_telemetry_right()),
        // The attention rail's rectangle, when drawn. The gate windows its
        // card check on this rather than on the mode, and reads the actual
        // rectangle rather than restating it.
        "rail_rect": crate::render::oi::presentation_telemetry::presented_rail()
            .map(|(x, y, right, bottom)| serde_json::json!([x, y, right, bottom])),
        // The spans the glyph path actually rasterised this frame.
        //
        // A renderer can know every label in the projection and display none
        // of them, and every other field here would look identical either way.
        // So the rendered spans are published, and the acceptance gate asserts
        // on them.
        //
        // These are *spans*, not strings: each records the text that was asked
        // for, the text that was actually drawn after truncation, and whether
        // truncation happened. A gate matching the requested text could
        // therefore pass against a frame that clipped the very string it
        // claimed to show; matching `visible_text` cannot.
        "content": crate::render::oi::surfaces::rendered_content(),
    });
    if let (Some(pose), Some(object)) = (pose, line.as_object_mut()) {
        let pose_value: serde_json::Value = serde_json::json!({
                "beat": pose.beat,
                // Both endpoints of any transition in flight, plus an explicit
                // flag. Without these a gate reading `beat` alone sees the
                // destination immediately and concludes the pose cut - which is
                // the opposite of what happened.
                "from_beat": pose.from_beat,
                "from_crouch": round_to(pose.from_crush),
                "from_lean": round_to(pose.from_lean),
                "from_lift": round_to(pose.from_lift),
                "from_reach": round_to(pose.from_reach),
                "from_energy": round_to(pose.from_energy),
                "from_focus": round_to(pose.from_focus),
                "transitioning": pose.transitioning,
                "crouch": round_to(pose.crouch),
                "lean": round_to(pose.lean),
                "lift": round_to(pose.lift),
                "reach": round_to(pose.reach),
                "energy": round_to(pose.energy),
                "focus": round_to(pose.focus),
            "event": pose.event,
        });
        object.insert("pose".to_owned(), pose_value);
    }
    if let Ok(mut file) = std::fs::OpenOptions::new()
        .create(true)
        .append(true)
        .open(&log_path)
    {
        use std::io::Write;
        let _ = writeln!(file, "{line}");
    }
}

pub(crate) fn finish_steady_interval(
    started: &mut Option<Instant>,
    cpu_started: &mut Option<f64>,
    elapsed_seconds: &mut f64,
    cpu_seconds: &mut f64,
) {
    let Some(start) = started.take() else {
        cpu_started.take();
        return;
    };
    *elapsed_seconds += start.elapsed().as_secs_f64();
    if let (Some(start_cpu), Some(end_cpu)) = (cpu_started.take(), process_cpu_seconds()) {
        *cpu_seconds += end_cpu - start_cpu;
    }
}

#[cfg(test)]
mod published_value_tests {
    use super::round_to;

    /// A published value must be the decimal the code wrote, not f32's idea of it.
    ///
    /// The composition's scales are `0.54`, `0.66`, `0.80` and `1.0`. Published
    /// through JSON they arrived as `0.5400000214576721` and
    /// `0.800000011920929` - the same numbers in f32, carried by the shortest
    /// representation that round-trips. Reading them is fine; *comparing* them
    /// is not. A gate asserting "the composition chose 0.54" fails against a
    /// number that is 0.54, which is the worst kind of failure: it teaches the
    /// next person to loosen the assertion instead of fixing the publisher.
    #[test]
    fn a_published_scale_is_the_decimal_the_code_wrote() {
        // The property is that publishing yields the *decimal* the code chose -
        // `0.54`, not the f32 nearest to it. It is not that the published f64
        // equals `f64::from(scale)`: `0.80_f32` is 0.800000011920929, and a
        // publisher faithful to f32 would emit that. What it must not do is
        // carry f32's shortest representation into the output, because then no
        // consumer can compare it against the constant the composition chose.
        for (scale, expected) in [(1.0_f32, 1.0_f64), (0.80, 0.8), (0.66, 0.66), (0.54, 0.54)] {
            let published = round_to(scale);
            assert_eq!(
                published, expected,
                "scale {scale} published as {published}, not the {expected} the code chose"
            );
            // And it must survive a JSON round trip unchanged, since that is how
            // a consumer actually reads it.
            let text = serde_json::to_string(&published).expect("a number serialises");
            assert!(
                !text.contains("0000") && !text.contains("2159"),
                "{text} carries f32's shortest representation"
            );
            let read: f64 = serde_json::from_str(&text).expect("a number parses");
            assert_eq!(read, expected, "{text} did not round-trip to the choice");
        }
    }

    /// Every published number goes through the publisher.
    ///
    /// The scale was written as `placed_scale()` while the position went
    /// through `round_to`, so the trajectory log published a clean position and
    /// an f32 shortest representation for the scale - side by side, in the
    /// same record. A reader comparing the published scale to the constant the
    /// composition chose would have seen them differ, with no indication which
    /// was the intended value.
    ///
    /// This asserts the source shape rather than the behaviour, because the
    /// behaviour depends on which fields happen to be published; the property
    /// is that there is one publisher and every field uses it.
    #[test]
    fn every_published_field_goes_through_the_publisher() {
        let source = include_str!("telemetry.rs");
        for field in ["\"x\"", "\"y\"", "\"scale\""] {
            let published = format!("{field}: round_to(");
            assert!(
                source.contains(&published),
                "field {field} is published without round_to; every published \
                 number must go through the same publisher"
            );
        }
    }

    /// Positions are sub-pixel, so they are published to two decimals.
    #[test]
    fn a_published_position_is_quantised() {
        assert_eq!(round_to(128.456), 128.46);
        assert_eq!(round_to(317.0), 317.0);
        // f32 cannot represent -4.005 exactly; it lands just below, so it
        // rounds away from zero. The publisher is faithful to the f32 it was
        // given, which is the only honest thing it can be.
        assert_eq!(round_to(-4.005), -4.01);
    }
}
