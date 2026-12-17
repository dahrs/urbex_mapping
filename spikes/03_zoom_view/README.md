# Spike 03 — zoomed views as extra votes (2026-12-09)

Question: does showing the model an enlarged view of the same map (same model and effort: opus, medium)
add evidence that a repeat of the same view does not? Motivation: ViCrop (arXiv 2502.17422) —
models usually look at the right place but miss small detail, and enlarging the region helps.

Setup: `run.py`, on the 3 known-answer fixtures, with spike 02's runs g0–g2 as the baseline (cached).

- **B**: production, 2 offset-grid passes at native scale.
- **B3** (control, `same input`): B plus a third native pass (same crop, re-asked).
- **Z**: the page as overlapping 576 px windows enlarged 1.78× to 1024 px, same prompt.
- **B+Z**: B and Z merged as 3 views (accept when all 3 agree, or when 2 of 3 agree).
- **R**: a 384 px window enlarged 2.67× around each POI left in review; confirmed when the zoom
  finds the same kind of place within 40 px.

## Results

Momoyama, 7 hand-labelled places, located / read per run g0, g1, g2:

| view | located | read | mean read |
|---|---|---|---|
| B | 6, 6, 4 | 5, 4, 3 | 4.0 |
| B3 (3rd native pass) | 6, 6, 4 | 5, 4, 3 | 4.0 |
| Z alone | 6, 5, 5 | 3, 4, 3 | 3.3 |
| **B+Z** | **7, 6, 4** | **6, 5, 4** | **5.0** |
| B+R | 6, 6, 4 | 5, 4, 3 | 4.0 |

- B+Z found 明治天皇陵 in all 3 runs; B and B3 missed it in all 3. A repeated native pass
  repeats the same miss; the zoom does not.
- Z alone is worse:
  - it invents places: 13–16 POIs on the fake terrain, where only the × exists;
  - it reads worse: 乃木神, reversed 殿皇天明孝, 黑→黒, 黑石碪址.

  As a third vote it is useful. Its invented places do not get accepted when all 3 views must
  agree: only the × is accepted on the fake terrain. With 2 of 3, one false POI is accepted. Its
  sloppier readings are mostly outvoted, but once (g1, on_map) the merged label became 黒.
- R changed nothing on Momoyama: the places B misses are absent, not in review. On the fake
  terrain it confirmed one false POI. Dropped.
- The × was found and accepted in every view and run.

## Cost

On a 1024 px fixture, Z is 4 calls against 2 for B. On a full page, Z's windows cover about 3.7×
the calls of one native pass, so B+Z ≈ 2.9× the cost of B.

## Verdict

The zoom view adds evidence that a repeated pass does not: +1 place read per run (4.0 → 5.0 of 7).
Use it only as a vote, never alone, with the "all views agree" acceptance rule. Labels should come
from the native passes, with Z only filling in when they have none. The sample is small (7 places
× 3 runs), so this should be confirmed on more hand-labelled crops before paying 2.9× on every page.

> Replay note (2026-12-17): run with stage 2 prompts up to code version 6. Stage 2 has since moved to
> the chars-first prompt (spike 06), which changes the cache keys: re-running this spike now asks
> the model again instead of replaying these results.
