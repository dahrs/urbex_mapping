# Spike 04 — reading quality vs. scan quality (2026-12-14)

Question: how much worse does stage 2 read as the scan gets worse, and does the zoom view (spike 03)
help at low quality?

Setup (`run.py`): Stanford's 1:25,000 sheet 京都東南部 (xk687yp0207; surveyed 1922, revised 1927–31,
public domain, 14640×11218 px). Three 1200 px crops: s1 Fushimi Inari and Tōfuku-ji, s2 Yamashina,
s3 Daigo. Each is shrunk 1×, 1.5×, 2×, 3× and 4× (JPEG q75); the NDL scans are about 3.5×. Opus,
medium effort, one run per level. B = production (2 passes); B+Z = B plus the zoom view, accepted
only when all 3 views agree.

Reference without hand labels: OpenStreetMap places projected onto the sheet through its printed
frame (lat/lon, Tokyo datum). The projection is off by ~40–200 m, so matches use 350 px (≈350 m).

- **verified**: distinct OSM places whose name matches an accepted label (old and new character
  forms treated as equal: 勸 = 勧, 寶 = 宝, 驛 = 駅 …);
- **key read**: of 13 places that surely existed by 1931 (notable temples and shrines, imperial
  tombs, stations opened by 1931), how many were read correctly.

"Key found" (any POI within 350 px) is printed too but is meaningless at that radius: some POI is
almost always that close.

## Results (sum over the 3 crops)

| shrink | crop px | B key read /13 | B+Z key read /13 | B verified | B+Z verified |
|---|---|---|---|---|---|
| 1× | 1200 | 3 | 4 | 6 | 6 |
| 1.5× | 800 | 6 | 8 | 6 | 7 |
| 2× | 600 | 5 | 6 | 6 | 8 |
| 3× | 400 | 0 | 0 | 1 | 1 |
| 4× | 300 | 1 | 1 | 1 | 1 |

## Findings

- **A cliff between 2× and 3×.** Printed names are ~35–60 px tall at full resolution: ~20–30 px
  (2×) still reads, ~12–20 px (3×) does not. Zoom does not help below the cliff (enlarging cannot restore lost pixels).
  The NDL scans (~3.5×) are below it for this scale of lettering.
- **Full resolution reads worse than 1.5×.** At 1200 px the page is tiled into four overlapping
  1024 px crops; at 800 px it is one image. Spike 05: it is the tiling (heavily overlapping tiles on a
  small page), not the lettering size.
- **Zoom helps above the cliff**: +1 to +2 key places read at 1×–2×. Same direction as spike 03.
- **Confident wrong readings pass the "all views agree" rule.** In s3 at 1×, 朱雀天皇陵 was read
  as the famous 明治天皇陵 by every view. Other misreadings: 茶臼天皇陵 at 1.5×, 桓武天皇陵 at 3×.
- **Spot heights were accepted as POIs** (140.5, 244.6, 32.27); stage 2 now drops bare numbers
  (code version 6). The table above predates that filter.

Small sample: 13 key places, one run per level, OSM-derived reference. Directions only.

> Replay note (2026-12-17): run with stage 2 prompts up to code version 6. Stage 2 has since moved to
> the chars-first prompt (spike 06), which changes the cache keys: re-running this spike now asks
> the model again instead of replaying these results.

> Correction (2026-12-17, spike 07): the frame used here is wrong. The printed corners are
> 135°45′10.4″–135°52′40.4″ E (not 135°45′–135°52.5′), and the map corners sit inside the thick border
> (TL ≈ 2271,1280 full-scan px, not 2000,1096). Projected OSM points were ~200–260 m east of the truth;
> the 350 m matching radius absorbed most of it, but the reference here is coarser than it looked.

> Note (2026-12-17): the OSM reference was fetched from overpass-api.de, whose robots.txt disallows
> `/api/` (checked afterwards); `run.py` now points at an instance that allows it.
