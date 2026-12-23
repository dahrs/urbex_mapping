# Spike 07 — georeferencing a sheet from its own names (2026-12-17)

Question: can stage 3 place a whole sheet on the map using only the names stage 2 read, matched to
OpenStreetMap, and how close does it get?

**Sheet**: Stanford xk687yp0207, 京都東南部 1:25,000 (surveyed 1922, revised 1927–31, public domain),
at half size (7320 × 5609 px; names ~20–30 px tall).

**Stage 2** (`annotate_sheet.py`): production chars-first prompt + judge, opus/medium, sonnet tie-breaker.
208 calls (63 tiles × 2 passes + judge). 474 places, 141 auto-accepted. (Run before the judge prompt
learned that modern character forms match the printed ones; see stage 2 v2 in the roadmap.)

**Truth**: the printed corner coordinates, read off the scan: 135°45′10.4″–135°52′40.4″ E,
34°55′–35°00′ N (Tokyo datum). The map corners were measured at 8× to ±2 px, and turned into a
4-corner homography (the scan is slightly skewed: the left edge drifts 79 px over the height),
then converted to WGS84 with the usual Tokyo-datum approximation. The fit never sees this.

**Method** (`georef.py`, no model calls): the ROADMAP's control-point plan.
1. Gazetteer: OSM named temples, shrines, historic sites, stations, schools, bridges, peaks, ponds
   and cemeteries inside a prior: printed corners + 2 km (4941 places), or only "around Kyoto"
   (~35 km box, 13636 places, no corner coordinates used).
2. Candidates: labels with ≥2 legible characters; equal after modern character forms (勸 = 勧) and a
   dropped trailing 駅, `?` as a one-character wildcard, or containment (≥3 characters).
3. Common names: only labels with exactly one candidate seed the fit; others join only as inliers.
4. RANSAC over similarity transforms (north-up ±20°, 0.2–50 m/px), inlier within 250 m, then
   two affine refits on the inliers. Leave-one-out (LOO) residuals per anchor.
5. Score: fitted vs truth position over a 25 × 25 grid of the map area.

## Results

| variant | prior | anchors | error median | p90 | max | LOO affine | LOO TPS |
|---|---|---|---|---|---|---|---|
| **full** | corners | 32 | **68 m** | 114 m | 158 m | 110 m | 107 m |
| full | region (no corners) | 32 | 68 m | 114 m | 158 m | 110 m | 107 m |
| no judge | corners | 30 | 92 m | 174 m | 243 m | 117 m | 110 m |
| no `?` wildcards | corners | 30 | 76 m | 116 m | 165 m | 107 m | 99 m |
| no common-name rule | corners | 31 | 118 m | 227 m | 313 m | 116 m | 122 m |
| no common-name rule | region | 32 | 70 m | 121 m | 167 m | 110 m | 101 m |

Anchors include 圓山公園, 高臺寺, 清水寺, 東本願寺, 七條大橋, 泉涌寺, 仲恭天皇陵, 稻荷神社, 勸修寺, 隨心院,
朱雀天皇陵, 藤森神社, 三寶院, 宇治陵, and peaks (音羽山, 大岩山, 千頭嶽, 笠取山). Fitted scale 2.09
m/px, rotation 0.4°.

## Findings

- **A sheet georeferences itself from its names to ~70 m median, ~160 m worst**, with no
  printed coordinates needed: the 35 km "around Kyoto" prior gives exactly the same fit. 32 of
  141 accepted places became anchors.
- **The judge improves the georeference**: 68 m vs 92 m median, 158 m vs 243 m worst, with the
  same detections. **`?` wildcards help a little** (68 vs 76 m). **The common-name rule matters**
  with the tight prior (68 vs 118 m median): without it, a repeated name seeds a wrong fit.
- **A thin-plate spline does not beat the affine** (LOO 107 vs 110 m): a survey sheet is affine
  to within the label noise. TPS only for hand-drawn or distorted maps, if at all.
- LOO residuals (~110 m) are larger than the fit's error (~70 m): each anchor is a label next to
  its feature, ~100–200 m from OSM's point, and with 32 anchors that noise averages out. The
  per-anchor LOO residual is the right uncertainty for a single place; the fit's error is better.
- **My spike 04 projection was wrong**: it assumed corners at 135°45′ / 135°52.5′ and the outer
  border as the frame. The sheet is offset by 10.4″ (≈260 m east) and the map corners sit inside
  the border. Spikes 04–06 matched within 350 m, which absorbed it, but their "found" checks were
  looser than they looked.

## Caveats

- One sheet, one run. The gazetteer is OSM (modern names; temples renamed or merged are missed).
- Truth = printed corners + an approximate datum shift (a few metres); the corners were read by hand.

## Part 3: production stage 3 on the same sheet (`check_production.py`)

`urbex_mapping.georeference` (built from this spike) with spike 08's six OSM queries (cached) and the
region prior: 31 anchors, **68 m median / 110 m p90 / 151 m worst**, the same as the spike. Before
contained names had to match the POI's kind (清閑寺 vs the underpass 清閑寺横断地下道), the wider
gazetteer gave 83 m: more partial matches made unique names ambiguous. Stage 2 v8 merge (spike 09),
no judge: 40 anchors, 95 m median / 195 m worst (v7 without judge: 102 / 251 m).

> Note (2026-12-17): the Overpass answers here (and in spikes 04 and 08) came from overpass-api.de,
> whose robots.txt disallows `/api/` for every user agent; this was checked only afterwards. The
> scripts now use instances that allow it, and production refuses disallowed ones.

## Part 4: the Geofabrik extract instead of Overpass (`check_extract.py`, 2026-12-22)

Same sheet, spike 08's query area (frame + 0.01°), the same selection rules, Geofabrik's
kansai-261221 against the Overpass answers cached on 2026-12-17:

| | Overpass | extract |
|---|---|---|
| features | 6,748 | 6,754 |
| shared | 6,733 | 6,733 |
| anchors | 31 | 31 |
| median / p90 / worst | 68 / 110 / 151 m | 68 / 110 / 151 m |

No shared feature moved (centres equal to 1e-5°). Only in Overpass (15): 8 relations that are not
areas (old highway routes 京街道, 鯖街道, and one building relation) plus a few features edited in the
five days between the two copies; only in the extract (21): small water nodes and new historic nodes.
The extract is now production's default gazetteer.
