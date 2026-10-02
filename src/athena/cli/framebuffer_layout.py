"""Collision-safe Buddy placement for the retained OI framebuffer."""

from __future__ import annotations

from athena.cli.animation import OIVisualState
from athena.presentation.scene import OIScene, tree_rows
from athena.presentation.semantics import VisualActionKind

__all__ = ["BuddyPlacement"]


class BuddyPlacement:
    """Compute deterministic mascot placement around scene content."""

    WORLD_WIDTH = 176
    WORLD_HEIGHT = 136

    @classmethod
    def position(
        cls, scene: OIScene, visual: OIVisualState, width: int, height: int
    ) -> tuple[int, int] | None:
        start_fx, start_fy = scene.anchors.get(visual.previous_anchor, scene.anchors["center"])
        end_fx, end_fy = scene.anchors.get(scene.buddy_anchor, scene.anchors["center"])
        progress = min(max(visual.transition, 0.0), 1.0)
        eased = progress * progress * (3.0 - 2.0 * progress)
        fx = start_fx + (end_fx - start_fx) * eased
        fy = start_fy + (end_fy - start_fy) * eased
        desired = (
            int(width * fx),
            int(height * fy) + (0 if progress >= 1 else int((1 - progress) * 10)),
        )
        # Search a stable ring of candidates and return the first that is
        # genuinely clear. A candidate that is merely on-screen but overlaps
        # real content is not a placement: the previous version fell through to
        # the last examined slot, which put Buddy over content the operator
        # needs. Returning None lets the caller render without Buddy rather
        # than draw it somewhere that hides information.
        for center_x, center_y in cls._candidates(desired):
            left = center_x - cls.WORLD_WIDTH // 2
            top = center_y - cls.WORLD_HEIGHT // 2
            if (
                left < 0
                or top < 0
                or left + cls.WORLD_WIDTH > width
                or top + cls.WORLD_HEIGHT > height
            ):
                continue
            if not cls.overlaps_content(scene, left, top, width, height):
                return center_x, center_y
        return None

    @classmethod
    def _candidates(cls, desired: tuple[int, int]) -> tuple[tuple[int, int], ...]:
        desired_left = round((desired[0] - cls.WORLD_WIDTH // 2) / 10) * 10
        desired_top = round((desired[1] - cls.WORLD_HEIGHT // 2) / 20) * 20
        candidates: list[tuple[int, int, int, int]] = []
        for radius in range(21):
            for dy, dx in (
                (0, 0),
                (-radius * 20, 0),
                (radius * 20, 0),
                (0, -radius * 10),
                (0, radius * 10),
                (-radius * 20, -radius * 10),
                (-radius * 20, radius * 10),
                (radius * 20, -radius * 10),
                (radius * 20, radius * 10),
            ):
                left, top = desired_left + dx, desired_top + dy
                candidates.append((abs(left - desired_left) + abs(top - desired_top), top, left, 0))
        ordered: list[tuple[int, int]] = []
        seen: set[tuple[int, int]] = set()
        for _distance, top, left, _ in sorted(candidates):
            center = (left + cls.WORLD_WIDTH // 2, top + cls.WORLD_HEIGHT // 2)
            if center not in seen:
                seen.add(center)
                ordered.append(center)
        return tuple(ordered)

    @classmethod
    def overlaps_content(cls, scene: OIScene, left: int, top: int, width: int, height: int) -> bool:
        right, bottom = left + cls.WORLD_WIDTH, top + cls.WORLD_HEIGHT
        return any(
            left < region_right
            and right > region_left
            and top < region_bottom
            and bottom > region_top
            for region_left, region_top, region_right, region_bottom in cls.content_regions(
                scene, width, height
            )
        )

    @staticmethod
    def content_regions(
        scene: OIScene, width: int, height: int
    ) -> tuple[tuple[int, int, int, int], ...]:
        """Reserved regions, measured from content that actually exists.

        Regions are derived from real projection content rather than reserved
        unconditionally. Reserving a band for content that is not present
        leaves Buddy with nowhere legal to stand, which is how a fixed layout
        ends up overlapping the very content it was trying to protect.
        """
        margin = max(18, width // 24)
        top = max(14, height // 22)
        regions: list[tuple[int, int, int, int]] = []

        # The header is always present.
        regions.append((margin, top - 2, width - margin, top + 63))

        # A transcript or status band only reserves space when there is
        # something to show in it.
        rows = max(
            len(list(tree_rows(scene.workspace_tree))), len(list(tree_rows(scene.runtime_tree)))
        )
        if rows:
            regions.append((margin, height - 103, width - margin, height - 34))

        # In idle the two trees flank a centre column; that column is only
        # reserved when the trees are populated.
        body_top = top + 78
        if scene.mode is VisualActionKind.IDLE:
            workspace = list(tree_rows(scene.workspace_tree))[:8]
            runtime = list(tree_rows(scene.runtime_tree))[:8]
            middle = width // 2
            for group, (start, end) in (
                (workspace, (margin, middle - 8)),
                (runtime, (middle + 8, width - margin)),
            ):
                for index, _ in enumerate(group):
                    regions.append(
                        (start, body_top - 2 + index * 20, end, body_top + 16 + index * 20)
                    )
        elif scene.entities:
            regions.append((margin, body_top - 2, width - margin, height - 106))
        return tuple(regions)
