#!/usr/bin/env python3
"""Check coarse visual invariants on the canonical high-density OI dump.

The OI renders at INFO_DENSITY_RATIO (4x) physical pixels per logical pixel.
This checker reads the dump's own dimensions rather than assuming 384x256, and
derives every region from the logical-space fractions the original 384x256
gates were calibrated in, so the same design intent is validated at whatever
raster the renderer actually produced.

The Buddy metrics are point-field metrics, not contiguous-block metrics: the
character is intentionally a sparse phosphor field, so gates that reward the
densest contiguous block reward the old design. This checker measures point
count, connectivity and silhouette extent instead.
"""

from __future__ import annotations

import subprocess
import sys

from PIL import Image


def fail(message: str) -> None:
    raise SystemExit(f"native-oi-visual: FAIL — {message}")


def decoded_image_dimensions(path: str) -> tuple[int, int]:
    with Image.open(path) as image:
        return image.width, image.height


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} OI.png", file=sys.stderr)
        return 2
    width, height = decoded_image_dimensions(sys.argv[1])
    if width < 384 or height < 256:
        fail(f"OI dump is {width}x{height}, smaller than the logical scene")

    image = Image.open(sys.argv[1]).convert("RGBA")
    raw = image.tobytes()

    def pixel(x: int, y: int) -> tuple[int, int, int, int]:
        offset = (y * width + x) * 4
        return tuple(raw[offset : offset + 4])  # type: ignore[return-value]

    def lit(x: int, y: int) -> bool:
        red, green, blue, alpha = pixel(x, y)
        channel_range = max(red, green, blue) - min(red, green, blue)
        # The Buddy palette is intentionally pale/neutral like the DAGOAL
        # reference, so chroma alone cannot distinguish foreground from the
        # dark field. Keep the chromatic threshold for colored telemetry while
        # admitting bright neutral phosphor cells.
        return alpha > 180 and max(red, green, blue) > 90 and (
            channel_range > 18 or max(red, green, blue) > 150
        )

    # Logical-space fractions (of the original 384x256 calibration) mapped to
    # the actual raster. Telemetry occupies the left/upper pane; the world lane
    # is the region below it, above the bottom edge.
    def logical_x(fraction: float) -> int:
        return round(width * fraction)

    def logical_y(fraction: float) -> int:
        return round(height * fraction)

    # 12/384 = 0.03125, 218/384 = 0.5677; 40/256 = 0.15625, 165/256 = 0.6445.
    telemetry_x0, telemetry_x1 = logical_x(12 / 384), logical_x(218 / 384)
    telemetry_y0, telemetry_y1 = logical_y(40 / 256), logical_y(165 / 256)
    # World lane: y 100..244 of 256 => 0.39..0.953.
    world_top, world_bottom = logical_y(100 / 256), logical_y(244 / 256)
    # Character search window in logical units: 36x56 logical pixels.
    character_w = round(width * 36 / 384)
    character_h = round(height * 56 / 256)

    # Summed-area table over the lit mask.
    prefix = [[0] * (width + 1) for _ in range(height + 1)]
    lit_mask = [[False] * width for _ in range(height)]
    for y in range(height):
        running = 0
        base = y * width * 4
        row_total = prefix[y + 1]
        row_above = prefix[y]
        mask_row = lit_mask[y]
        for x in range(width):
            offset = base + x * 4
            red = raw[offset]
            green = raw[offset + 1]
            blue = raw[offset + 2]
            if raw[offset + 3] > 180 and (
                red > 90 or green > 90 or blue > 90
            ) and (
                max(red, green, blue) - min(red, green, blue) > 18
                or max(red, green, blue) > 150
            ):
                running += 1
                mask_row[x] = True
            row_total[x + 1] = row_above[x + 1] + running

    def window_sum(left: int, top: int, w: int, h: int) -> int:
        return (
            prefix[top + h][left + w]
            - prefix[top][left + w]
            - prefix[top + h][left]
            + prefix[top][left]
        )

    lit_count = prefix[height][width]
    if lit_count < 120 * (width // 384) * (height // 256):
        fail(f"OI phosphor field is nearly empty ({lit_count} lit pixels)")

    telemetry_lit = sum(
        lit(x, y)
        for y in range(telemetry_y0, telemetry_y1)
        for x in range(telemetry_x0, telemetry_x1)
    )
    # Scale the telemetry floor with density (area grows ~16x from 384x256 to
    # 1536x1024; keep the same per-logical-pixel expectation).
    telemetry_floor = 80 * (width // 384) * (height // 256)
    if telemetry_lit < telemetry_floor:
        fail(f"active telemetry lane is nearly empty ({telemetry_lit} lit pixels)")

    # --- Point-field actor metrics ----------------------------------------
    #
    # The Buddy is a sparse phosphor point field, not a contiguous block.
    # Locate it by finding the region with the highest *point density* (lit
    # pixels relative to a local window) in the world lane, then measure its
    # silhouette extent and connectivity rather than rewarding contiguity.

    # Slide a character-sized window and find the one with the highest lit
    # count (not density: the world floor is sparse, and a scanline border
    # would win a density contest). Same search as before, now over the real
    # raster.
    best = 0
    box = None
    for top in range(world_top, world_bottom - character_h):
        for left in range(round(width * 12 / 384), width - character_w):
            density = window_sum(left, top, character_w, character_h)
            if density > best:
                best = density
                box = (left, top, left + character_w, top + character_h)

    if box is None:
        fail("world actor does not have a recognizable point-field footprint")
    box_left, box_top, box_right, box_bottom = box

    # Silhouette extent: the longest contiguous vertical run of rows with at
    # least one lit pixel inside the box. A point field has lit rows separated
    # by dark space, so "contiguous rows with >=1 point" is the right extent
    # measure; a collapsed sliver still fails it.
    occupied_rows = 0
    longest_run = 0
    current_run = 0
    for y in range(world_top, world_bottom):
        if any(lit_mask[y][x] for x in range(box_left, box_right)):
            current_run += 1
            longest_run = max(longest_run, current_run)
        else:
            current_run = 0
    occupied_columns = sum(
        any(lit_mask[y][x] for y in range(world_top, world_bottom))
        for x in range(box_left, box_right)
    )
    if longest_run < 12 or occupied_columns < 18:
        fail(
            "world actor does not have a recognizable point-field footprint "
            f"(contiguous_rows={longest_run}, columns={occupied_columns})"
        )

    # Point count inside the actor box: the character's dot field should have
    # a real number of discrete phosphor points, not a solid fill.
    actor_points = window_sum(box_left, box_top, character_w, character_h)
    if actor_points < 40:
        fail(f"world actor point field is too sparse ({actor_points} points)")

    # Connected point components: count 8-connected islands of lit pixels in
    # the actor box. A point field has many; a solid block has one.
    components = 0
    visited = [[False] * character_w for _ in range(character_h)]
    for dy in range(character_h):
        for dx in range(character_w):
            if visited[dy][dx] or not lit_mask[box_top + dy][box_left + dx]:
                continue
            components += 1
            stack = [(dy, dx)]
            visited[dy][dx] = True
            while stack:
                cy, cx = stack.pop()
                for ny in range(max(0, cy - 1), min(character_h, cy + 2)):
                    for nx in range(max(0, cx - 1), min(character_w, cx + 2)):
                        if (
                            not visited[ny][nx]
                            and lit_mask[box_top + ny][box_left + nx]
                        ):
                            visited[ny][nx] = True
                            stack.append((ny, nx))
    if components < 8:
        fail(f"world actor is a solid block, not a point field ({components} components)")

    # No post-process scanline may dominate a row.
    def horizontal_run_bounds(y: int) -> tuple[int, int, int]:
        mask_row = lit_mask[y]
        longest = current = 0
        longest_start = longest_end = 0
        current_start = 0
        for x in range(width):
            if mask_row[x]:
                if current == 0:
                    current_start = x
                current += 1
                if current > longest:
                    longest = current
                    longest_start = current_start
                    longest_end = x
            else:
                current = 0
        return longest, longest_start, longest_end

    row_bounds = [horizontal_run_bounds(y) for y in range(height)]
    long_rows = [
        (y, start, end, length)
        for y, (length, start, end) in enumerate(row_bounds)
        if length > width * 0.72
    ]

    def is_authored_panel_border() -> bool:
        if len(long_rows) != 2:
            return False
        (top, top_start, top_end, _), (bottom, bottom_start, bottom_end, _) = long_rows
        if bottom - top < 32 * (height // 256):
            return False
        if abs(top_start - bottom_start) > 12 * (width // 384) or abs(top_end - bottom_end) > 12 * (width // 384):
            return False
        left_band = range(
            max(0, min(top_start, bottom_start) - 8 * (width // 384)),
            min(width, max(top_start, bottom_start) + 4 * (width // 384)),
        )
        right_band = range(
            max(0, min(top_end, bottom_end) - 4 * (width // 384)),
            min(width, max(top_end, bottom_end) + 9 * (width // 384)),
        )
        middle_rows = range(top + 3, bottom - 2)
        left_support = sum(any(lit(x, y) for x in left_band) for y in middle_rows)
        right_support = sum(any(lit(x, y) for x in right_band) for y in middle_rows)
        span = max(1, bottom - top - 5)
        return left_support >= span * 0.45 and right_support >= span * 0.45

    max_row = max(range(height), key=lambda y: row_bounds[y][0])
    if row_bounds[max_row][0] > width * 0.72 and not is_authored_panel_border():
        fail(
            "a scanline-like full-width foreground overlay dominates the scene "
            f"(row={max_row}, contiguous_lit={row_bounds[max_row][0]})"
        )
    dense_rows = sum(length > width * 0.55 for length, _, _ in row_bounds)
    if dense_rows > 18 * (height // 256):
        fail(f"CRT treatment is too dense ({dense_rows} high-occupancy rows)")

    print(
        "native-oi-visual: PASS — "
        f"{width}x{height}, {lit_count} phosphor pixels, telemetry {telemetry_lit}, "
        f"actor {actor_points} points / {components} components"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
