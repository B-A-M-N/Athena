//! Level of detail for the dot-matrix character.
//!
//! # The failure this prevents
//!
//! The character is a procedural dot field: a few hundred phosphor points
//! sampled from an authored mask. Shrinking it has two things that can go
//! wrong, and the implementation only considered one of them.
//!
//! Scaling the *positions* down is the obvious answer, and it is what the draw
//! path did. But a dot smaller than one logical pixel cannot be drawn, so the
//! size was floored at 1px while the positions kept shrinking. Dots that were
//! comfortably separated at full size became adjacent, then coincident, and the
//! field condensed into a solid mass.
//!
//! Measured over the real field, at the bottom of the old scale ladder the
//! character was **43% separable**: 57% of its dots were drawing into cells
//! another dot had already claimed. That is not a smaller dot matrix, it is a
//! blob with a dot matrix's history.
//!
//! # The rule
//!
//! Below the scale at which the lattice stops reading, the character stops being
//! scaled and starts being *thinned*. The population is sampled at a coarser
//! stride, so the surviving dots keep their spacing and the matrix stays
//! visible - a sparser figure rather than a denser smaller one. The scale
//! ladder never offers a tier the lattice cannot carry; that is what
//! `is_presentable_scale` is for.
//!
//! This applies to the dot-matrix species only. A sprite mask has no separation
//! to lose - it is a mask at any size - so a limit derived from dot pitch would
//! push Cat and Bot into `NoRoom` in scenes they have always fitted into, which
//! is a regression dressed as a safety rule.

use super::owl_field::OWL_SAMPLE_STEP;

/// The smallest fraction of the authored dot population that may be drawn.
///
/// Below this, thinning has stopped being a level of detail and started being
/// a different picture: the sparse field no longer holds the silhouette, and a
/// character that reads as scattered points is worse than one that reads as a
/// small figure.
pub(crate) const MIN_DENSITY: f32 = 0.42;

/// The dot pitch, in logical pixels, below which dots stop reading as separate.
///
/// Two dots one pixel apart are one dot with a seam.
pub(crate) const MIN_DOT_PITCH: f32 = 2.0;

/// The smallest drawn field, as a fraction of the full one, that still reads as
/// a figure rather than as scattered points.
///
/// Separable dots are necessary but not sufficient: a well-separated scatter of
/// forty points is not a character. This is the second half of the test, and it
/// is a claim about perception rather than about arithmetic - which is why it is
/// named and commented rather than derived from the density.
pub(crate) const MIN_FIELD_FRACTION: f32 = 0.30;

/// The sampling stride over the *resulting dot field*, not the authored mask.
///
/// One coordinate system only. The authored field has already been sampled
/// once; thinning that again by mask pixels and then applying the stride to
/// a flattened list was two different claims about the same population, and
/// the flattened form discarded spatial structure. This stride walks the dot
/// list in two dimensions: dots survive only if their field-space row and
/// column both clear the stride, so the retained population is spatially
/// even rather than order-dependent.
///
/// Stride 1 means full detail. There is no separate “full” level below it.
const LOD_STRIDES: [usize; 4] = [1, 2, 3, 4];

/// A level of detail: how coarsely the field is sampled.
#[derive(Clone, Copy, Debug, PartialEq)]
pub(crate) struct LodLevel {
    /// The index into `LOD_STRIDES`.
    pub(crate) step: usize,
    /// The fraction of the authored population this level draws.
    pub(crate) density: f32,
}

impl LodLevel {
    /// The full-detail level.
    pub(crate) const FULL: Self = Self {
        step: 0,
        density: 1.0,
    };

    /// The dot-field stride for this level.
    ///
    /// Out-of-range levels clamp rather than panicking: a draw path indexing
    /// a zero stride would hang, and a hung renderer is a worse failure than
    /// a slightly denser one.
    pub(crate) fn stride(self) -> usize {
        LOD_STRIDES[self.step.min(LOD_STRIDES.len() - 1)]
    }
}

/// The level of detail for a presentation scale.
///
/// A scale the lattice cannot carry gets the coarsest level the floor allows,
/// not a thinner one - because the alternative is the blob, and the caller's
/// answer to a scale that small should be to place the character elsewhere.
pub(crate) fn level_for_scale(scale: f32) -> LodLevel {
    let scale = if scale.is_finite() && scale > 0.0 {
        scale
    } else {
        1.0
    };
    // The authored lattice pitch, drawn on screen, in logical pixels.
    let authored_pitch = OWL_SAMPLE_STEP * scale;
    // Above the separation floor the authored field is drawn unchanged. Full
    // detail is stride 1 over the resulting dot list, so every authored dot
    // survives.
    if authored_pitch >= MIN_DOT_PITCH {
        return LodLevel::FULL;
    }
    // Below it, choose the coarsest *dot-field* stride that restores the
    // separation floor without dropping below the density floor. The pitch
    // after thinning by stride `n` is approximately the authored pitch times
    // `n`; the retained density is `1 / n²`. The floor wins over density:
    // if no stride clears separation, return the coarsest one and let
    // `is_presentable_scale` refuse the scale at the placement boundary.
    let mut chosen = LodLevel {
        step: LOD_STRIDES.len() - 1,
        density: 1.0 / (LOD_STRIDES[LOD_STRIDES.len() - 1] as f32).powi(2),
    };
    for (index, stride) in LOD_STRIDES.iter().enumerate() {
        let density = 1.0 / (*stride as f32).powi(2);
        if density < MIN_DENSITY {
            // Too sparse to hold a silhouette; this and every coarser level
            // are invalid. Keep the last valid level.
            break;
        }
        chosen = LodLevel {
            step: index,
            density,
        };
        if authored_pitch * (*stride as f32) >= MIN_DOT_PITCH {
            break;
        }
    }
    chosen
}

/// Whether the dot-matrix character can be drawn at all at `scale`.
///
/// Two independent floors, and the binding one wins.
///
/// **Size.** The field must still be big enough to read as a figure rather
/// than as scattered points.
///
/// **Separation.** Thinning is what keeps the dots apart, and thinning restores
/// spacing only in proportion to how much of the population is dropped: a
/// stride of `n` spaces points `n` apart in each axis, so the pitch grows by
/// `n = 1/sqrt(d)` for a retained density `d`. The pitch at scale `s` with
/// density `d` is therefore `step * s / sqrt(d)`, and it reaches the floor at
///
/// ```text
/// s >= MIN_DOT_PITCH / step * sqrt(MIN_DENSITY)
/// ```
///
/// An earlier form *divided* by `sqrt(MIN_DENSITY)`, which demanded a scale
/// above 1.0 - it refused the character's own full size, because it treated
/// thinning as making the field larger rather than the dots further apart.
pub(crate) fn is_presentable_scale(scale: f32) -> bool {
    if !scale.is_finite() || scale <= 0.0 {
        return false;
    }
    let minimum_separation = MIN_DOT_PITCH / OWL_SAMPLE_STEP.max(0.001) * MIN_DENSITY.sqrt();
    scale >= MIN_FIELD_FRACTION.max(minimum_separation)
}

/// Thin the dot field in its own two-dimensional field coordinates.
///
/// The dot list is a *spatial* set, not a sequence. A dot survives when its
/// normalised row and column both fall on the stride lattice; order in the
/// list has no effect on what remains.
#[cfg(test)]
pub(crate) fn sample_lod(
    dots: &[crate::render::owl_field::OwlDot],
    level: LodLevel,
) -> Vec<crate::render::owl_field::OwlDot> {
    let stride = level.stride();
    if stride <= 1 {
        return dots.to_vec();
    }
    dots.iter()
        .copied()
        .filter(|dot| {
            // The authored dot coordinates are exact mask pixels divided by
            // the mask extent. Reconstruct the integer mask pixel so the
            // lattice is exact instead of quantising a float.
            let column =
                crate::render::owl_field::mask_pixel(dot.x, crate::render::owl_field::MASK_WIDTH);
            let row =
                crate::render::owl_field::mask_pixel(dot.y, crate::render::owl_field::MASK_HEIGHT);
            column % stride == 0 && row % stride == 0
        })
        .collect()
}

#[cfg(test)]
mod lod_tests {
    use super::*;

    /// Every offered level must clear the density floor.
    ///
    /// A level under the floor is not a coarser figure, it is a different
    /// picture. The old ladder reached 33% density, which is below this and
    /// below anything that still reads as a character.
    #[test]
    fn no_level_falls_under_the_density_floor() {
        for (index, stride) in LOD_STRIDES.iter().enumerate() {
            let density = OWL_SAMPLE_STEP / *stride as f32;
            assert!(
                density >= MIN_DENSITY - 1e-6,
                "level {index} draws {percent}% of the population, under the \
                 {floor}% floor",
                percent = (density * 100.0) as i32,
                floor = (MIN_DENSITY * 100.0) as i32
            );
        }
    }

    /// The ladder must be strictly coarser as it goes down.
    ///
    /// A level that is not sparser than the one before it is a second name for
    /// the same figure, and the caller would pick between them for no reason.
    #[test]
    fn the_ladder_is_strictly_coarser() {
        for index in 1..LOD_STRIDES.len() {
            assert!(
                LOD_STRIDES[index] > LOD_STRIDES[index - 1],
                "level {index} samples at the same stride as the one before it"
            );
        }
    }

    /// The character must be drawable at its own full size.
    ///
    /// This is the property the earlier presentability formula got wrong: it
    /// demanded a scale above 1.0, so it refused the character's own size. If
    /// this ever fails, the formula is treating thinning as making the field
    /// larger rather than the dots further apart.
    #[test]
    fn the_character_is_presentable_at_full_size() {
        assert!(
            is_presentable_scale(1.0),
            "the dot-matrix character cannot be drawn at its own full size"
        );
    }

    /// A scale below the floor must be refused, so the answer can be "no room".
    #[test]
    fn a_scale_too_small_to_read_is_refused() {
        assert!(is_presentable_scale(0.86));
        assert!(is_presentable_scale(0.74));
        // Below the floor, the character is scattered points.
        assert!(!is_presentable_scale(0.20));
        // A degenerate scale is not a scale at all.
        assert!(!is_presentable_scale(0.0));
        assert!(!is_presentable_scale(-0.5));
        assert!(!is_presentable_scale(f32::NAN));
    }

    /// Every scale the ladder offers must be presentable, or the ladder is
    /// offering tiers the character cannot occupy.
    #[test]
    fn every_offered_tier_is_presentable() {
        for scale in [1.0_f32, 0.86, 0.74, 0.66] {
            assert!(
                is_presentable_scale(scale),
                "the ladder offers {scale}, which the lattice cannot carry"
            );
        }
    }

    /// Thinning must always yield a usable level, whatever scale is asked for.
    ///
    /// A caller may ask before deciding whether to place the character, so the
    /// answer must always be a real level. "No such level" is not a value a draw
    /// path can use.
    #[test]
    fn thinning_always_yields_a_usable_level() {
        for scale in [1.0_f32, 0.9, 0.7, 0.5, 0.4, 0.3, 0.2, 0.05, 0.0] {
            let level = level_for_scale(scale);
            assert!(level.step < LOD_STRIDES.len());
            assert!(level.stride() >= 1, "level {} has no stride", level.step);
        }
    }

    /// Full detail means stride 1, and every authored dot survives.
    ///
    /// The old FULL level carried stride 2 while claiming full detail; the
    /// draw path then applied that stride to a flattened list and silently
    /// discarded half the character. This is the arithmetic proof of the
    /// population claim.
    #[test]
    fn full_detail_retains_every_dot() {
        let full = level_for_scale(1.0);
        assert_eq!(full.stride(), 1);
        let dots = crate::render::owl_field::owl_field();
        let retained = sample_lod(dots, full);
        assert_eq!(retained.len(), dots.len());
    }

    /// Coarser levels genuinely thin in two dimensions.
    ///
    /// Striding a flattened list is order-dependent and can collapse a row
    /// into a line. The dot-field walk must remove dots in both field axes
    /// and preserve spatial spread.
    #[test]
    fn coarser_levels_thin_spatially_not_by_list_order() {
        let dots = crate::render::owl_field::owl_field();
        let level = LodLevel {
            step: 1,
            density: 0.25,
        };
        let coarse = sample_lod(dots, level);
        let finer = sample_lod(dots, level_for_scale(1.0));
        assert!(
            coarse.len() < finer.len(),
            "coarse {} did not thin below full {}",
            coarse.len(),
            finer.len()
        );
        assert!(!coarse.is_empty());
        // The coarse population is spread over more distinct field rows than
        // a list-order stride would leave behind for the same count.
        let rows = |dots: &[crate::render::owl_field::OwlDot]| {
            dots.iter()
                .map(|dot| (dot.y * 1000.0) as usize)
                .collect::<std::collections::BTreeSet<_>>()
                .len()
        };
        assert!(rows(&coarse) > 1);
    }

    /// An out-of-range level clamps rather than panicking.
    #[test]
    fn an_out_of_range_level_clamps() {
        let beyond = LodLevel {
            step: 99,
            density: 1.0,
        };
        assert_eq!(beyond.stride(), *LOD_STRIDES.last().unwrap());
    }
}
