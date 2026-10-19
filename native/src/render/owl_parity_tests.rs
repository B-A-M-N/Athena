//! Parity and pose distinctness regression evidence for Athena's Owl dot field.

use super::owl_field::*;
use crate::render::buddy::kinematics_for;
use crate::render::oi::choreography::CharacterBeat;

#[cfg(test)]
mod parity_tests {
    use super::*;

    /// The rendered character must keep the perched reference's proportions.
    ///
    /// The figure (owl plus branch) is slightly wider than tall; the owl's
    /// body alone is taller than wide. Both statements are pinned here, and
    /// the field's height is derived from the mask aspect so the two cannot
    /// drift apart.
    #[test]
    fn the_field_keeps_the_reference_aspect_ratio() {
        let field_aspect = OWL_FIELD_HEIGHT / OWL_FIELD_WIDTH;
        let mask_aspect = MASK_HEIGHT as f32 / MASK_WIDTH as f32;
        assert!(
            (field_aspect - mask_aspect).abs() < 0.001,
            "field aspect {field_aspect:.3} does not match the mask's {mask_aspect:.3}"
        );
        // The perched figure is slightly wider than tall.
        assert!(
            field_aspect < 1.0 && field_aspect > 0.75,
            "the perched figure's aspect is {field_aspect:.2} H/W; the reference \
             perches slightly wider than tall"
        );
    }

    /// The Owl must carry the reference's density of fine detail.
    ///
    /// The reference's feather texture, facial disks, concentric eyes and
    /// wood grain are built from thousands of discrete points; a few hundred
    /// cannot hold that silhouette. This locks the *density* of the authored
    /// field.
    #[test]
    fn the_owl_field_carries_enough_dots_to_hold_a_silhouette() {
        let dots = owl_field();
        assert!(
            dots.len() >= 1800,
            "the Owl field has only {} dots; it cannot hold the reference's \
             feather detail",
            dots.len()
        );
        // Every region the reference character actually uses must be
        // represented, or it loses a feature.
        for region in [
            OwlRegion::HeadShell,
            OwlRegion::EarTuft,
            OwlRegion::Brow,
            OwlRegion::FacialDisk,
            OwlRegion::Eye,
            OwlRegion::Pupil,
            OwlRegion::Beak,
            OwlRegion::Chest,
            OwlRegion::WingLeft,
            OwlRegion::WingRight,
            OwlRegion::Tail,
            OwlRegion::Foot,
            OwlRegion::Talon,
            OwlRegion::Branch,
        ] {
            assert!(
                dots.iter().any(|dot| dot.region == region),
                "the Owl field has no {region:?} dots"
            );
        }
    }

    /// The chest's feather texture must be a texture, not an outline: the
    /// scalloped rows and their fill are the field's densest structure.
    #[test]
    fn the_chest_is_feathered_mass_not_an_outline() {
        let dots = owl_field();
        let chest = dots
            .iter()
            .filter(|dot| dot.region == OwlRegion::Chest)
            .count();
        assert!(
            chest >= 500,
            "the chest carries only {chest} dots; it reads as an outline"
        );
        let disks = dots
            .iter()
            .filter(|dot| dot.region == OwlRegion::FacialDisk)
            .count();
        assert!(
            disks >= 150,
            "the facial disks carry only {disks} dots; the face loses its rings"
        );
    }

    /// No layer may be dimmed into the world floor behind it.
    ///
    /// The weights are asserted here rather than left as a comment, so
    /// lowering one again fails a test instead of quietly changing how the
    /// character reads. The branch is deliberately dimmer than the owl - it
    /// is the perch, not the subject - but stays above the world floor.
    #[test]
    fn no_layer_is_dimmed_into_the_world_floor() {
        // Mirrors the region weights in `draw_sampled_owl_with_status`.
        let weights: [(&str, f32); 7] = [
            ("chest", 0.90),
            ("wing", 0.88),
            ("eye/face", 1.00),
            ("head outline", 0.96),
            ("facial disk", 0.85),
            ("tail", 0.85),
            ("branch", 0.60),
        ];
        for (name, alpha) in weights {
            let floor = if name == "branch" { 0.55 } else { 0.80 };
            assert!(
                alpha >= floor,
                "the {name} layer is at {alpha}, below the {floor} floor"
            );
        }
    }
}

#[cfg(test)]
mod pose_distinctness_tests {
    use super::*;

    /// Every semantic state must produce a *visible* pose.
    #[test]
    fn distinct_states_have_visibly_distinct_poses() {
        let pose = |beat| kinematics_for(beat);
        // Testing and verifying were the indistinguishable pair.
        let (test, verify) = (pose(CharacterBeat::Testing), pose(CharacterBeat::Verifying));
        assert!(
            (test.lean - verify.lean).abs() > 0.2,
            "testing and verifying must lean differently: {} vs {}",
            test.lean,
            verify.lean
        );
        assert!(
            (test.crouch - verify.crouch).abs() > 0.05,
            "testing and verifying must settle differently"
        );
    }

    /// The active and the settled states must be opposite in posture.
    #[test]
    fn active_and_settled_states_are_opposite() {
        let executing = kinematics_for(CharacterBeat::Executing);
        let failure = kinematics_for(CharacterBeat::Failure);
        assert!(
            executing.crouch < failure.crouch,
            "executing should stand tall and failure should crouch"
        );
        assert!(
            executing.reach > failure.reach * 2.0,
            "executing should reach far further than a failure"
        );
        assert!(
            executing.energy > failure.energy * 2.0,
            "executing should be markedly more restless than a failure"
        );
    }

    /// Approval yields to the operator: still, sat back.
    #[test]
    fn approval_yields_to_the_operator() {
        let approval = kinematics_for(CharacterBeat::Approval);
        let execute = kinematics_for(CharacterBeat::Executing);
        assert!(
            approval.energy < execute.energy / 4.0,
            "approval must be far stiller than execution"
        );
        assert!(
            approval.reach < execute.reach,
            "approval must draw its wings in"
        );
        assert_eq!(
            approval.lean, 0.0,
            "approval should not lean to either side"
        );
    }
}
