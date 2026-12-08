# Spike 02 — find a drawn × on a synthetic map

**Kept as a reference test** (ROADMAP §7), not throwaway: extend it as stages 3–4 are built.

**Question:** given a map whose ground truth is known exactly, does stage 2 find a single × with a
name, and how far off is it?

**Setup** (`run.py`): a 1024 px window of GSI standard-map tiles (地理院タイル — free with attribution;
Google Maps screenshots were not used: its terms forbid reuse) at zoom 16 over Fushimi, Kyoto
(1.96 m/px). Fake terrain drawn over it (random contours, a winding river, vegetation marks), then
a black × at pixel (613, 377) = 135.772165 E, 34.935368 N with a fictional vertical name 「黑石砦址」.
Two variants: `terrain_only` (no real map underneath) and `on_map` (real GSI map underneath). Real
stage-2 `Annotator`, Opus, 2 passes. ~4 min total.

**Results (2026-12-07, prompt with area-name rule):**

| Variant | POIs | × found at | Error | Label | Confidence |
|---|---|---|---|---|---|
| terrain_only | 1 | (610, 380) | 4 px ≈ 8 m | 黑石砦址 (exact), known_as null | 1.0 |
| on_map | 78 | (608, 376) | 5 px ≈ 10 m | 黒石砦址 (modern 黒 for printed 黑) | 1.0 |

- The fake terrain produced no false positives; the fictional name wasn't "completed" from knowledge.
- On the real map the × still stands out among 77 real modern symbols, but the label slipped to the
  modern character form despite the prompt — a small transcription drift worth watching on old sheets.
- Position accuracy (~5 px) is better than on the real NDL sheets (~10–20 px, spike 01): a crisp
  isolated symbol is easier to place than a faded scan.

Fixtures for `tests/acceptance/test_understanding.py`: `data/fixtures/understanding/synthetic_cross_*`
(recorded with `--record`). Map data: 地理院タイル (国土地理院).
