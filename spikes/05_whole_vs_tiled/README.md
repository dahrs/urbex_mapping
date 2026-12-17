# Spike 05 — tiling vs. lettering size at full resolution (2026-12-15)

Question: spike 04 read more key places from the 800 px (1.5× shrunk) crops than from the 1200 px
originals. Is it because 1200 px is tiled into four 1024 px crops, or because big lettering reads
worse?

Same crops, reference and scoring as spike 04 (with stage 2's new spot-height filter). Opus,
medium effort, B only (2 passes, both must agree).

- **T**: 1200 px, production tiling (4 overlapping 1024 px crops per pass) — spike 04's 1× replies.
- **W**: 1200 px sent whole (lettering stays large), 2 runs.
- **S**: 800 px sent whole (= production at that size), 2 runs (the first is spike 04's 1.5×).

## Results (sum over the 3 crops)

| view | key read /13 | verified | accepted |
|---|---|---|---|
| T (tiled, 1200 px) | 3 | 6 | 21 |
| W (whole, 1200 px) | 5, 7 | 7, 9 | 17, 19 |
| S (whole, 800 px) | 6, 7 | 6, 6 | 15, 18 |

## Findings

- **The tiling is what hurt, not the lettering size**: whole at 1200 px reads as well as 800 px
  (W ≈ S), and both beat the tiled version. Shrinking pages is not worth doing.
- This case is extreme for tiling: on a 1200 px page the four 1024 px tiles overlap by ~85%, so
  every place is detected up to 4× per pass and must be merged. A full sheet uses 1024 px tiles
  with 160 px overlap, where that happens only along tile edges. The likely cause is that merge
  (labels differ between near-duplicate detections), not names cut at tile edges — untested.
- Run-to-run spread is large (s3 whole: 0 then 2 key places read), so differences of 1–2 places
  are noise at this sample size.
- The 1200 px whole image also misread 朱雀天皇陵 (as 仁明天皇陵), so the confident misreadings from
  spike 04 are not specific to tiling.

> Replay note (2026-12-17): run with stage 2 prompts up to code version 6. Stage 2 has since moved to
> the chars-first prompt (spike 06), which changes the cache keys: re-running this spike now asks
> the model again instead of replaying these results.
