# Spike 12 — zoomed second look at a POI's position (2026-12-27)

Question: stage 2 places a POI on a whole-sheet grid. On a closer look, does the model put it on the place's
map symbol, nearer the modern feature? (Roadmap §7.3, "zoom-in refinement".)

Setup: `run.py` takes every POI that stage 4 matched by name or surveyed height, so its modern feature is
known. For each one:
- It crops a 256 px window around stage 2's position and enlarges it 3× with a labelled 64 px grid.
- It asks the stage 2 model (opus, effort medium) for the centre of the place's *symbol* (`prompt.md`): the
  dot of a spot height, not its figure. A reply comes back in about 13 s.
- Results are scored as the distance from the matched feature, in metres, before and after the zoom.

The test sheets are 京都近傍 14 (rural, 49 POIs, all located) and 京都近傍 7 (city, 40 of 42 located). Replies
are cached in `data/raw/cache/spike12/`.

## Results

First measured through the sheet's stage 3 fit (the frame, shifted onto the names' median offset), as
`run.py` does. With that fit the zoom looks mixed: rural heights improve from 54 to 34 m, but city heights
get worse, from 45 to 58 m (closer in only 25% of cases).

The cause is the fit, not the zoom. Measured against the frame alone, survey points (131 height matches,
all 10 sheets) lie 1 m north and 15 m east of stage 2's position. The 15 m east is stage 2 marking the
figure, not the dot. Name anchors lie 44 m south. So the names' shift moves every POI by ~40 m that
precise points don't need. The zoom moves a POI correctly onto its symbol, and that bias then shows up as
error.

Re-scored against the frame alone (`rescore.py`):

| sheet | POIs | stage 2 median | zoom median | stage 2 p90 | zoom p90 | zoom closer |
|---|---|---|---|---|---|---|
| 14 rural | heights 39 | 46 m | **25 m** | 190 m | 181 m | 69% |
| 14 rural | names 10 | 130 m | 33 m | 243 m | 260 m | 60% |
| 7 city | heights 16 | 44 m | **28 m** | 174 m | 153 m | 81% |
| 7 city | names 24 | 376 m | 363 m | 803 m | 787 m | 54% |

City names are measured to the centre of large features (a temple ground, a campus), so they say little
either way.

## Findings

- **The zoom works on both sheets**: the median error on heights falls from ~45 m to ~27 m. What is left
  over is small: E 10–13 m, N −4 to 22 m.
- **It does not touch the tail.** The p90 stays at 150–260 m, so the radius, which is set by the tail,
  would hardly shrink. Those far-off POIs are ones stage 2 put in the wrong place, or the wrong match.
- **Stage 3's names shift is a bias.** Survey points agree with the frame alone to within a few metres
  north–south. Named features sit ~40 m south of their symbol (OSM's or GSI's placement of named
  things), so shifting the whole sheet onto them misplaces everything else.

## Decision (2026-12-27): not adopted

- **No zoom pass.** At best it saves ~20 m on a median of ~45 m, while the p90 stays at 150–260 m and the
  radius, ~270 m, stays where it is. Saving 20 m only matters when what is left is short, and here it isn't.
  It isn't worth one extra model call per POI and a stage 2 pass to maintain.
- **Stage 3's names shift is kept.** The offset from the frame alone depends on what the point is measured
  against (`offsets.py`, all 10 sheets, matches of small features, median north–south):

  | Reference | n | Median offset from the frame alone |
  |---|---|---|
  | survey points | 131 | 1 m north |
  | GSI temple symbols | 102 | 14 m south |
  | GSI shrine symbols | 26 | 20 m south |
  | OSM temples | 85 | 30 m south |
  | OSM shrines | 33 | 29 m south |
  | name anchors | 76 | 44 m south |

  So no single shift is right for every kind of place. Measured on the whole stage 4 output, with the shift
  set to zero, results are a little worse:

  | Shift | Median radius | Height matches | Missing | Priority 1 |
  |---|---|---|---|---|
  | names (kept) | 276 m | 133 | 534 | 189 |
  | none | 254 m | 125 | 555 | 198 |

  The difference is small next to the radius either way.
