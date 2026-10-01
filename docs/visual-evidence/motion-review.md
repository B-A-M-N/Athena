# Motion review — the character's trajectory, watched

The three temporal gates prove *where* the character was on every presented
frame. This is the part they cannot answer: whether the movement reads well.
That needs the frames watched, and the per-frame state read alongside them.

## Method

`ATHENA_NATIVE_BUDDY_TRAJECTORY` records the position the renderer drew;
`ATHENA_NATIVE_OI_SERIES` records the framebuffer for each. Driving
execute -> approval and reading both gave the path; instrumenting
`buddy_position` gave the ease state (`from`, `target`, `current`, progress)
per frame.

## Defect found: a cut left the ease walking an abandoned route

A blocked route cuts the character to its destination. The cut set `current` but
left `from` at the old position, so the ease that followed interpolated from a
point the character was no longer at.

| phase  | from       | target     | rendered      | progress |
|-------|------------|------------|---------------|---------:|
| 3.054 | (328, 178) | (328, 178) | (328, 178)    | 1.000 |
| 3.180 | (328, 178) | (343, 128) | **(343, 128)** | 0.350 |
| 3.296 | (328, 178) | (343, 128) | (338, 141)    | 0.672 |
| 3.416 | (328, 178) | (343, 128) | (342, 129)    | 1.000 |
| 3.533 | (328, 178) | (343, 128) | (343, 128)    | 1.000 |

At 3.180 the character is already at its destination with the ease 35%
complete. It slides *back* to (338, 141) and arrives again at 3.416. The
operator sees the character appear at the approval card's neighbour, jump back
down the screen, and reappear — a flash, not a walk.

## The fix

`apply_cut` rewrites `from` as well as `current`, so the motion state describes
where the character is and the ease has nothing to travel. It is extracted from
`buddy_position` so it is testable without a live framebuffer — the only place
the defect was ever visible.

## Verified across every transition

Nine live transitions, checking that the trajectory never revisits ground it has
left:

    into_approval   out_of_approval   into_failure
    approval_to_fail  cat_into_approval  bot_into_approval
    anchor_flip     idle_to_search     sparse_to_dense

All nine show exactly **one** move and no revisits, including the mascot and
anchor changes.

## The fix is bounded: easing still works

The cut cases cannot distinguish "eased there" from "jumped there" — they look
identical. So the clear-route case is asserted separately, against the same
`apply_cut`:

- a clear route keeps `from` where the character is, and the ease produces
  several distinct positions strictly between the endpoints, monotonic in x;
- a cut produces exactly one.

Both are mutation-checked. Making `apply_cut` ignore `route_clear` — turning
every move into a teleport — fails both. Without that second test the fix would
have been free to break every ordinary move and no cut test would have noticed.

## What the trajectory gates could not have found

Every position in the broken sequence was legal: (338,141) clears the card, and
so does (342,129). The trajectory gate passed throughout, correctly — it tests
where the character may be, not how it got there. Only watching the sequence
showed the flash.

That is the boundary between the two kinds of evidence: **a gate that checks
legality will never find a motion artefact.**
