# OI golden comparison — approved baseline vs current renderer

Generated 2026-09-27. The approved baseline in
`native/assets/oi/visual-goldens/` was NOT modified; the current render was
captured into a scratch directory.

## Gate state

- `native-visual-smoke` refuses: the manifest's `renderer_revision` predates
  this work. Correct behaviour - it will not compare against a stale approval.
- `native-cabinet-golden` refuses: the cabinet baseline is **unbound** (no
  `cabinet-golden.json`).
- `native-layout` passes at all five required sizes.
- The 45-fixture OI matrix captures and passes its own visual invariants.

## Measured drift

All 45 fixtures exceed the 0.08 RMSE tolerance, clustering 0.11-0.12.

## Two corrections I had to make to my own reading

I got this wrong twice before getting it right, and both errors are worth
recording because they are easy to repeat.

**First error.** I read a pixel-difference image as showing the whole scene
emptied, and reported the current render as "substantially emptier". The diff
image highlights *any* changed pixel, and a CRT simulation produces a small
global difference between two captures. Sampling the same chassis pixel in
both files gives `srgb(11,12,13)` - identical. The 572,820 differing pixels are
mostly a ~2/255 sub-pixel offset, not a layout change. I over-read a diff image
without checking a single value in it.

**Second error.** I hypothesised the floor attenuation was erasing the scene
and measured "regions" by guessing crop coordinates. Those crops were landing
on the chassis *below* the CRT and on the card's own fill, not on the floor.
With coordinates derived from the renderer's own layout dump, the open floor
measures **102 in the current render against 75 in the approved baseline** -
brighter, not dimmer. The attenuation hypothesis was wrong, and I would have
"fixed" a non-problem had I trusted the guessed crops.

## What is actually true

Splitting the aperture into bands (coordinates from the layout dump):

| band            | approved | current | delta |
|-----------------|---------:|--------:|------:|
| header          | 48  | 62  | +14 |
| telemetry top   | 175 | 150 | -25 |
| telemetry low   | 117 | 117 |   0 |
| world top       | 82  | 81  |  -1 |
| world mid       | 91  | 83  |  -8 |
| world low       | 104 | 98  |  -6 |
| card            | 121 | 104 | -17 |
| **whole scene** | **97** | **92** | **-5** |

The scene is 5% dimmer overall, concentrated in the telemetry's upper band and
the card. The floor and world are essentially unchanged.

## What the side-by-side shows

The telemetry column is where the change is most visible, and it is an
improvement rather than a loss. The approved baseline shows doubled, ghosted
text and repeated rows - the symptom of the old line budget truncating a line
list that had been appended without ranking. The current render shows
distinct, well-spaced lines with per-file status marks:

    WORKSPACE
      |- SRC/ATHENA [v] READY
      +- TESTS   [v] READY
    ... NATIVE.RS [>] READING

which is the ranked selection the telemetry work was meant to produce.

The card is dimmer (-17) because the approval card's own fill is unchanged but
the rail header band moved, per the fix that stopped `+2 MORE` being drawn
through the card title.

## What a human still needs to decide

Whether the current appearance is an acceptable replacement for the approved
baseline. It is measurably different everywhere, but the largest visible change
- the telemetry - is the intended improvement, not a defect. The approved images
remain in place and untouched until someone says otherwise.

The floor attenuation strength remains an open design question. The evidence
above shows the open floor is *brighter* than the approved baseline, so the
attenuation is not currently over-applied; whether it should be reduced further
is a judgement against AthenaBOX(7) and DAGOAL v8.

## Side-by-side review of the remaining states

I looked at the states rather than measuring them, which is what the earlier
parts of this document were getting wrong.

**failure** (`failure-approved-vs-current.png`) - a clear improvement. The
approved baseline shows doubled, ghosted telemetry text and a tangle where the
failure marker should be. The current render shows `TASK FAILED` in red, a
clean `RESULT MISMATCH DETECTED`, and per-file status marks in the workspace
list. Nothing is lost.

**test** (`test-approved-vs-current.png`) - the same improvement. The approved
baseline's telemetry is double-drawn; the current render is single-drawn and
readable.

**read** (`read-approved-vs-current.png`) - the one place worth a second look.
The visual fixture sends no `code_view`, so the renderer has no file to show
and draws a placeholder. That is correct behaviour - the review asks for the
decorative fallback to be unmistakably abstract, and inventing prose would be
claiming a file the operator was never given. But the first version of the
placeholder was a box of short centred ticks, which still read as a small
document. The ticks are now left-aligned at a fixed inset, so the regularity
is the signal: prose has a ragged right edge, this has none.

## A note on the failed fixture

The `read` and `test` fixtures carry no `code_view` because the visual smoke
fixture does not construct one. That is a gap in the *evidence*, not the
renderer: the real-text branch of the reading scene is not exercised by these
goldens at all. It is exercised by unit tests, but a golden showing a real
document is what would prove the branch visually.

## The read fixture now carries a code_view

The gap I named earlier is closed: the visual fixture supplies a real file, so
the branch that draws actual text is exercised by a reviewed image
(`read-with-code-view.png`) rather than only by unit tests.

Adding it required three fixes, none of which the unit tests could have found:

1. **The real-text branch was unreadable.** It called the `pixel_text`
   convenience wrapper, which picks its own scale, and the result was a block of
   three-pixel dot grids. The *shape* of a document with none of its content -
   worse than the placeholder it replaced, because it looked like text. It now
   uses the same `pixel_text_styled` at the same scale and style the telemetry
   column uses, so it renders like the rest of the scene.

2. **The document block was sized for a schematic, not a font.** The line pitch
   was 4px while the scene's glyphs are 7px tall, so every line of real text
   overlapped the one above it. The placeholder hid this - its ticks were
   abstract anyway - but text needs room.

3. **Indentation was counted in bytes.** `str::len` is bytes, so a tab measured
   one character and the reconstructed line was indented wrongly for every line
   containing one.

I only found these by looking at the rendered frame. A capture that exercises
the branch is the only thing that could have.

## Script defects found while doing this

The visual smoke script had two pre-existing breakages, both of which had been
masked because the run never reached them:

- The capture loop read `$GOLDEN_DIR` in bash, but the directory is only ever
  assigned to the lowercase `golden_dir`. Under `set -u` that is an unbound
  variable, so the golden-update path aborted before writing anything.
- The fixture program was a Python one-liner inside a shell `$( ... )` inside
  double quotes. Adding a multi-line dict made the shell execute Python as
  shell. The fixture now lives in `scripts/visual-smoke-fixture.py`, where it
  has no quoting hazards and can be read.

Both are guarded by `tests/unit/scripts/test_embedded_script_syntax.py`, which
runs `bash -n` and parses each embedded program.
