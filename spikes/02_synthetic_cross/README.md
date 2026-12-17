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

## Model × effort comparison (`compare.py`, 2026-12-08)

Same stage-2 prompt (with the classification rework), 2 passes, on three images: the two × maps
above and the real Momoyama NDL crop scored against hand-labelled truth
(`data/fixtures/understanding/ground_truth_momoyama.json`, 7 places). *Located* = a POI of the right
kind within 40 px; *read* = and its label is right. One run per config, so small differences are noise.

| Config | s/call | × fake terrain (err, label) | × on real map (err, label) | Momoyama located / read | false POIs on fake terrain |
|---|---|---|---|---|---|
| **opus / low** | **18** | 4 px, 黑石砦址 ✓ | **4 px, 黑石砦址 ✓** | **5/7 / 4/7** | 1 |
| opus / medium | 24 | 5 px ✓ | 19 px ✓ | 5/7 / 3/7 | 1 |
| opus / high | 52 | 4 px ✓ | 20 px, 黒 (modernised) | 4/7 / 0/7 | 1 |
| sonnet / low | 11 | 25 px ✓ | **missed** | 3/7 / 2/7 | 0 |
| sonnet / medium | 23 | 27 px ✓ | 29 px, 黒石碑址 ✗ | 3/7 / 1/7 | 0 |
| sonnet / high | 62 | 13 px ✓ | 27 px, 黒石碑地 ✗ | 2/7 / 0/7 | 1 |
| haiku / low–high | 56–76 | missed or ✗, 3–67 false POIs | missed | 0–1/7 / 0/7 | 3–67 |

- **Opus is needed for these maps.** Sonnet is fine on a clean synthetic mark but misses or misreads
  half the real places and drops the × on a busy map; Haiku is unusable (and, oddly, the slowest).
- **More effort does not help — it hurts.** Opus/high is 3× slower and reads worse: it "corrects"
  labels (陵大御治明, 社本乃, 黒 for 黑) and reverses text inconsistently. Low effort reads best.
- Misses common to all: 桃山中學 is cut by the left edge of this 1024 px crop (not an issue on full
  pages, where it is mid-crop), 桓武天皇陵 is a small faint vertical label. 明治天皇陵 is misread by
  every config (陵天治明 etc.) — a blurred label next to an English caption.
- Timing: opus/low ≈ 18 s per crop call → a full 4094×2807 sheet (≈44 calls, 2 passes) ≈ 13 min,
  all 12 Kyoto NDL map pages ≈ 2.6 h of quota, vs ≈ 9 h estimated at the CLI default.

## Opus effort consistency (3 independent runs each, 2026-12-08)

Same as above but Opus only, with `secondary_label` in the prompt, 3 runs per effort (separate caches,
so fresh calls). Momoyama scored against the 7 hand-labelled places.

| Effort | s/call | Located (3 runs) | Read (3 runs) | × on real map |
|---|---|---|---|---|
| low | 16–20 | 5, 5, 5 = 15/21 | 2, 0, 4 = 6/21 | label right 3/3 |
| **medium** | **25** | **6, 5, 6 = 17/21** | **4, 4, 5 = 13/21** | **label right 3/3, 4–13 px** |
| high | 54–66 | 4, 6, 5 = 15/21 | 3, 4, 3 = 10/21 | label missed 3/3 (once "police box") |

- **Decision: opus / medium** (`URBEX_LLM_EFFORT=medium` default) — best on every measure; rule was
  best result, cheapest on a tie, and it wasn't a tie.
- Low's single good run above (4/7 read) was luck: it reverses right-to-left text about half the
  time (趾城山桃, 陵后皇憲昭). High reads well when it reads, but drops or "corrects" labels.
- No config ever found 桓武天皇陵 (small faint vertical label); 明治天皇陵 is misread by everything
  (桃山御陵 = its modern name leaking into `label`, or reversed).
- `secondary_label` works: English captions attach to their place, no English-only POIs.
- Test fixtures `reply_*_opus-medium_pass*.txt` are run 0's replies, copied byte-exact from cache.

## Prompt revision after the first Kyoto page (2026-12-08)

Changes: sheet context (title, year, bounds; "expect map vocabulary and proper names") in the system
prompt; prompts written for any language with multilingual examples; explicit skip rules (area names,
至〜 markers, line names, spaced names = one label); in code, CJK gaps joined, a CJK label on a pre-1946
sheet that starts with a name-final character (址, 陵, 驛, ...) reversed, and symbol-less area/marker/
line names dropped. Tried and dropped: asking for labels in image order (ignored), and asking for the
x of the first/last character (the positions followed the order written, not the print: fixed 0, broke 1).

opus/medium, 3 runs each (r = old prompt, g = new):

| | Momoyama located | read | worst run | × within 30 px | × label exact |
|---|---|---|---|---|---|
| r0–r2 | 17/21 | 13/21 | 5 / 4 | 6/6 | 6/6 |
| g0–g2 | 16/21 | 12/21 | 4 / 3 | 4/6 | 5/6 |

Kyoto page ndl:1118645:6, the real target: 163 → 150 POIs, "other" 96 → 64, reversed labels 2 → 0,
area names / 至〜 markers / line names 16 → 0; review share unchanged at 69%. Kept the new prompts;
the acceptance bars were lowered to the g runs' worst (see tests/acceptance/test_understanding.py).
Tagging the × maps as a modern sheet made opus write 黑 as 黒 (4 of 6), so they stay tagged as the
1928 sheet whose area they show.

> Note (2026-12-17): the acceptance tests no longer replay `reply_*_pass*.txt`; they replay
> `replies_<fixture>_opus-medium.json`, recorded by `tests/acceptance/record_understanding_replies.py`
> with the chars-first prompt and the judge.
