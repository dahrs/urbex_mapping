# Spike 06 — stopping confident misreadings (2026-12-17)

Problem (spike 04): the model fills characters it cannot read from names it knows — 朱雀天皇陵
read as 明治天皇陵, 仁明天皇陵, 茶臼天皇陵 — and every view agrees, so the wrong name is accepted.

Setup (`run.py`): spike 04's 3 crops at 1200 px (sent whole), 800 px and 600 px — 9 pages, 39
key-place slots (13 places × 3 sizes). Opus, medium effort. Reference: OpenStreetMap, as in spike 04.

0. **baseline**: production prompt, 2 passes (cached).
1. **chars-first**: same call, the label is read character by character first ("?" for any
   character not legible in the print), then the whole name, keeping a "?" for each character
   that cannot be reliably deduced. 2 passes.
2. **+judge**: for each accepted, named place of step 1, an enlarged crop with the place circled;
   opus reads the name itself (characters first, "?" allowed) and says correct / wrong / unreadable.
   2 opus votes; sonnet breaks a tie; if the votes split between correct and unreadable, opus
   judges once more with the readable names nearby. "Correct" keeps the label, otherwise the
   deciding judge's reading replaces it.
3. **+judge v2** (same replies, free): "unreadable" keeps the label but leaves it in review
   instead of erasing it; "wrong" merges the judges' readings character by character ("?" where
   they differ; old/new forms such as 稻/稲 agree) and ignores kana readings of a kanji label.

Scores: **key read** = key place read exactly; **partial** = read with "?" and every legible
character right (朱?天皇陵); **misread** = a confident name (no "?") ending like a nearby real place
(天皇陵, 寺, 神社 …) but with the wrong name before it.

## Results (sum over 9 pages)

| step | key read /39 | key partial | verified | misreads | accepted | with "?" |
|---|---|---|---|---|---|---|
| 0 baseline | 16 | 0 | 19 | **3** | 43 | 0 |
| 1 chars-first | 14 | 4 | 16 | 1 | 58 | 20 |
| 2 +judge | **18** | 2 | 19 | **0** | 58 | 15 |
| 3 +judge v2 | 17 | 3 | 18 | **0** | 52 | 12 |

Baseline misreads: 仁明天皇陵, 眞宗院, 茶臼天皇陵. Chars-first: 神恭天皇陵 (the judge corrected it to
仲恭天皇陵).

## Findings

- **Chars-first alone lowers misreads (3 → 1) and makes uncertainty visible** (20 names with "?"),
  but turns some correct readings into partial ones: −2 key reads, +4 partial. It also accepts
  more places (58 vs 43). At 1200 px it read 朱雀天皇陵 correctly, where the baseline said 仁明天皇陵.
- **The judge is the bigger gain.** On a tight, enlarged crop it fills many "?" correctly
  (稻? → 稻荷, ??院 → 隨心院, 東?寺 → 東福寺, 天皇陵 → 朱雀天皇陵) and fixes misreads
  (神恭 → 仲恭). Result: the most key reads and no misreads.
- Sonnet was needed for 2 of 39 judged names, and the nearby-names call for 2.
- **The judge's own failures**, which v2 addresses:
  - "unreadable" on correct names (通天橋, 稻荷神社, 女人堂, 月輪南陵) erased them to "???". v2 keeps
    them, but in review.
  - Some readings are kana pronunciations (いなり, ふじのもり, ちゃうす…てんのうりょう — the 茶臼
    guess again, spelled out). v2 drops those.
  - v2 trades 1 key read for safety: 17 vs 18.
- **Open risk**: the judge reads the most prominent name near the circle, not necessarily the
  circled place's. In s3 at 800 px, two different POIs (天皇陵 and 茶屋) were both renamed 朱雀天皇陵.
- **Cost**: 18 detection calls against 84 judge calls (2 per named place). In production that
  would multiply stage 2's cost by ~4–5. Batching all places of a crop into one judge call
  (numbered circles) would bring it back to ~2 calls per crop — untested.

## Round 2: the judge chooses, it does not read (`judge_options.py`)

Round 1's judge wrote its own readings, which brought back guessing (kana pronunciations, a 藤森
guess for 寺??). In round 2 the judge is shown the passes' draft readings as lettered options and
answers with a letter, "none" or "unreadable", plus the positions of the characters it doubts.
Same votes (2 opus, sonnet on a split, nearby names only on an option-vs-unreadable split).
Outcome: the chosen draft, a kanji draft over a kana one; for none/unreadable the draft keeps its
length, with "?" at doubted positions (all if none given) and where the drafts differ.

- **4 per place**: an enlarged crop per place, as round 1.
- **5 batched**: one image per page (enlarged to ≤1536 px) with all judged places numbered; one
  call answers for every place.

| step | key read /39 | key partial | verified | misreads | with "?" | judge calls |
|---|---|---|---|---|---|---|
| 0 baseline | 16 | 0 | 19 | 3 | 0 | — |
| 2 round-1 judge | 18 | 2 | 19 | 0 | 15 | 84 |
| 4 options, per place | 17 | 4 | 19 | 0 | 20 | ~80 |
| 5 options, batched | 17 | 3 | **20** | 0 | 17 | ~26 |

- Both option judges match round 1 (±1) with no misreads and no invented readings: everything
  they output is a draft or a draft with "?".
- **Batched ≈ per place at about a third of the calls.** Sonnet was needed for 4 places
  batched (1 per place), the nearby-names call for 2 (1).
- Lengths are kept: a rejected 4-character draft comes back as ????, not ???.
- Correct names are still sometimes erased (通天橋 → ???, 女人堂 → ??? per place; ?寶院 → ???
  batched): the accepted price.
- Limit of choosing only: when the drafts split a name into two places (s3: 天皇陵 and 茶屋 for
  朱雀天皇陵), the judge can only reject the fragment, not recover the name.

Verdict: chars-first prompt + batched option judge. Stage 2 cost ≈ 2× today (2 detection passes
+ 2 judge calls per crop, plus a few tie/context calls).

Small sample (one run per step, 9 pages); directions, not rates.

> Correction (2026-12-17, spike 07): the frame used here is wrong. The printed corners are
> 135°45′10.4″–135°52′40.4″ E (not 135°45′–135°52.5′), and the map corners sit inside the thick border
> (TL ≈ 2271,1280 full-scan px, not 2000,1096). Projected OSM points were ~200–260 m east of the truth;
> the 350 m matching radius absorbed most of it, but the reference here is coarser than it looked.
