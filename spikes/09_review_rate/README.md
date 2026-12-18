# Spike 09 — why 70% of a sheet's places land in review (2026-12-17)

Question: spike 07's sheet had 333 of 474 places in review. Why, and what can be fixed cheaply?

`analyse.py` replays spike 07's stage 2 from its cache (no model calls) and sorts every review place:

| cause | places |
|---|---|
| one pass only, nothing within 80 px in the other pass | 200 (101 unlabelled symbols; 52 near a crop edge in the missing pass) |
| one pass only, a different detection nearby | 68: mostly two names printed close together, correctly kept apart |
| one pass only, a matching reading nearby that the merge kept apart | 6 (稻/稲, `?` vs a character) |
| both passes, kinds differ, one side "other" | 45 (毘沙門堂 temple / other) |
| both passes, two real kinds | 14 |

Fixes (stage 2 code version 8): "other" is no opinion in the agreement check, and labels link through
`common.cjk.readings_agree` (old/new forms, `?` as any character, at least half the characters read alike).

`remerge.py` re-merges the same detections; `--judge` reruns the judge (≈75 new calls, the judged set changed):

| | accepted | anchors | median | p90 | worst |
|---|---|---|---|---|---|
| v7, no judge | 141 | 29 | 102 m | 178 m | 251 m |
| v8, no judge | 184 | 40 | 95 m | 145 m | 195 m |
| v7 + judge | 141 | 31 | 68 m | 110 m | 151 m |
| **v8 + judge** | **184** | **40** | **70 m** | **103 m** | **133 m** |

(Production stage 3, region prior, spike 08's OSM queries; scored against the printed corners as in spike 07.)

## Findings

- **The fix is worth it**: +43 accepted places, +9 anchors, a smaller worst case (151 → 133 m) at the
  same median. Accepted places are what stage 4 can make claims about.
- **The real limit is recall per pass**: 200 places are seen by one pass and not the other at all,
  half of them unlabelled symbols. Only more looking (a third pass, or asking the judge whether a
  one-pass place is there) would confirm them; both cost calls (ROADMAP §10).
- Crop edges explain about a quarter of the misses (52 of 200), not most of them.

One sheet, one run.
