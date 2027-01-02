# urbex_mapping — project plan & roadmap

Living planning document. Source of truth for *which tools, in what order, and what's still
undecided*. Requirements and contracts that shouldn't change just because a tool choice does —
what each stage must produce, its invariants — live in [`SPEC.md`](SPEC.md) and are cited here
as "Spec §n". Coding standards (lint/type/test enforcement) belong in a future `CLAUDE.md` once
Phase 0 lands, not here.

## 0. Constraints that shape every decision below

- **Compute**: runs on the same Raspberry Pi as `ye_olde` — aarch64, no GPU. Any step that
  would normally reach for a local GPU model (segmentation, local vision LLM) is ruled out by
  default; it either goes through a cloud API or stays classical/CPU-only. Memory is also
  limited: large scans (hundreds of megapixels are common in map archives) must be processed
  with tools that stream/tile rather than load the whole image into RAM.
- **Disk**: tight on this Pi. Size up every dependency and the raw-image corpus before
  installing/downloading; raw scans can be hundreds of MB each.
- **Budget**: free/OSS everywhere, with one accepted exception — the map-understanding step
  (legend/POI/label reading) is allowed a small recurring spend on a multimodal LLM API,
  because the free fallback (classical OCR + hand-written heuristics) is a real accuracy cliff,
  not a minor one. Every other paid option encountered gets flagged, not silently adopted —
  see §8.
- **Quality bar**: same rigor as `ye_olde` — typed, tested, logged, reproducible. Not repeated
  in full here; a `urbex_mapping/CLAUDE.md` should be written in Phase 0 mirroring that pattern
  (ruff, mypy --strict, pytest, pydantic at boundaries, rotating-file logging, boundary-only
  broad exception handling, `uv` for reproducible envs).
- **GDAL reproducibility (decided in Phase 0)**: GDAL is a native library `uv.lock` can't pin
  on its own, so it comes bundled inside the `rasterio` wheel instead of from `apt` — verified
  2026-12-05 that `rasterio` 1.5.2 ships a `cp313 manylinux_2_28_aarch64` wheel (~38 MB
  download). Added as a dependency when stage 3 work starts (spike §7.2), not before.

## 1. Architecture shape

Four independent stages, chained only through on-disk, schema-validated artifacts (Spec §5).
Each stage can be developed, tested, and rerun in isolation; a stage only needs to know the
*shape* of its input, not how the previous stage produced it.

```
[1] retrieval  →  [2] understanding  →  [3] georeference  →  [4] diff
 (scrape old      (legend/POI/label      (warp old pixel       (overlay vs modern
  maps, store      extraction via         coords → modern         data, highlight
  uniformly)       multimodal LLM)        lon/lat)                missing POIs)
```

### Orchestrator

Airflow/Dagster/Prefect-Cloud-style always-on schedulers are the wrong fit for a single Pi
doing mostly I/O-bound work with no fixed schedule. Recommendation: a **thin custom
orchestrator** — a `typer` CLI with one subcommand per stage plus a `run-all`, with skip logic
keyed on input hashes + stage version (Spec §5). No daemon, no server process idling on the Pi.

- If dependency tracking between many artifacts gets hard to manage by hand: **Snakemake**
  (free, OSS, file-dependency DAG with built-in retries) is the first upgrade. It does *not*
  schedule runs — for "run every night", a systemd timer or cron calling the CLI is enough.
- **Prefect** (self-hosted core is free) adds scheduling, retries, and a run-history UI, at the
  cost of a persistent local server — more than this project needs at its current scale.
- Flag, not default: Prefect Cloud / Dagster Cloud (paid, hosted) — more polish, not needed at
  one-Pi scale.

## 2. Repo layout

One folder per stage, everywhere: the package, the CLI, the data, the fixtures and the tests all
split the same way, so finding "stage N's X" never needs a search. Packages marked *(planned)*
are created when their phase starts (§9).

```
src/urbex_mapping/
  cli/                 the only boundary layer: app.py (`main`, catch-all + logging setup) and one
                       command module per stage (retrieve.py, then understand.py, ...)
  common/              shared by every stage: config.py, logging.py, geo.py (bboxes, Tokyo datum, catalogue
                       frames), http.py, claude_cli.py, cjk.py (character forms, reading agreement, name
                       matching), osm.py + osm_extract.py (today's OSM features by kind, stages 3 and 4),
                       projection.py (local metres), japanese_dates.py (era dates → years)
  contracts/           inter-stage artifacts (spec §0–§4), one module each — raw_map_asset.py, then
                       map_annotation.py, georeferenced_map.py, map_diff.py. The only thing one
                       stage may import from another's side (spec §5)
  retrieval/           stage 1: base.py (MapSource + retrieve loop), models.py (stage-internal),
                       storage.py, sites/<site>.py
  understanding/       stage 2 (planned): extraction loop, prompts/, response cache, review queue
  georeference/        stage 3: anchors.py (names → candidate control points), fit.py (RANSAC + affine,
                       leave-one-out), frame.py (printed-frame check), georeference.py (runner, gates)
  diff/                stage 4: compare.py (POI vs OSM + GSI, statuses), diff.py (runner), export.py (GeoJSON),
                       viewer.html (review page template)
  orchestrator/        (planned, Phase 6): run-all + skip logic (spec §5)
data/                  raw/ and processed/ are gitignored symlinks to the external drive
  fixtures/<stage>/<source>/   checked-in, byte-exact recordings for tests (HTTP and LLM)
  raw/                 stage 1 output: manifest.jsonl, duplicates.jsonl, images/<hash[:2]>/,
                       cache/<source>/ (a source's working files, e.g. Konjaku tiles)
  processed/<stage>/   stage 2–4 output (processed/understanding/, processed/georeference/, ...)
tests/
  unit/<package>/test_<module>.py   mirrors src/urbex_mapping/ one-to-one
  acceptance/test_<stage>.py        one whole stage against fixtures
  conftest.py, fakes.py             shared fixtures and fakes
spikes/<nn>_<topic>/   Phase 1 throwaway experiments (§7): ruff-linted, not type-checked or
                       tested, never imported by src/
eval/                  (planned) manual live-LLM quality harness — not run in CI (spec §6)
docs/                  SPEC.md, this file, adr/ for non-obvious decisions
.github/workflows/     lint-and-test.yml
```

One entrypoint layer only (`cli/`). An earlier draft had both a CLI and per-stage `scripts/`
wrappers — two boundary layers doing the same job.

## 3. Data contracts between stages

Schemas and their invariants are specified in Spec §0–§4 (`RawMapAsset`, `MapAnnotation`,
`GeoreferencedMap`, `MapDiff`), each a `pydantic.BaseModel` serialized to JSON, with the final
`MapDiff` as GeoJSON so it's viewable directly in QGIS or a plain Leaflet/MapLibre page.

## 4. Stage detail (tooling, per Spec §1–§4)

### Stage 1 — Retrieval (Spec §1)

**Built (2026-12-06)** — `urbex retrieve ndl` / `urbex retrieve konjaku`:

- `retrieval/base.py`: `MapSource` (a site implements only `discover(region)` and `fetch(ref)`)
  and the shared `retrieve()` loop — skip already-stored refs, dedup by content hash, `--limit`.
- `common/http.py`: every request is robots.txt-checked, spaced per host by max(1 s,
  Crawl-delay), retried with backoff on 429/5xx/network errors. Optional contact in the
  user-agent via `URBEX_HTTP_CONTACT` (set it yourself; never hardcoded).
- `retrieval/storage.py`: content-addressed images + append-only `manifest.jsonl` under `data/raw/`.
- `sites/ndl.py`: SRU discovery → keep records with a IIIF manifest link (= internet-public) →
  one asset per manifest page. Pages include covers and duplicate-exposure shots (marked on the
  scan, 「露光量違いの為重複撮影」); filtering those is stage 2's job, not retrieval's.
- `sites/konjaku.py`: catalog parsed from the tile-service page (59 regions, 318 layers, 100
  pre-1937); coverage found top-down from z8 (404 = not covered, so only children of existing
  tiles are probed); each asset is a 16×16-tile block (4096 px, ~2.4 m/px at z16) with its bounds
  as a source georeference (Spec §1). Raw tiles and 404s are cached under `data/raw/cache/konjaku/`
  so nothing is ever requested twice.
- `sites/stanford.py` (2026-12-17): discovery from a series' index map (sheet bounds + IIIF manifest);
  images at half size (7320 px, ~9 MB). The catalogue dates only the series (1915–1942), so each sheet
  is dated from its printed margin note: the side margins (6 IIIF crops) go to the LLM, which
  transcribes the note; `common/japanese_dates.py` turns 大正十一年…同六年 into years, and the latest
  is the edition year. Unreadable → skipped. 10 scanned sheets cover the Kyoto pilot box.
  The index bounds are the printed frame corners (Tokyo datum, within ~10 m of the printed degrees on 京都近傍 7),
  stored as each asset's `catalogue_extent` (2026-12-22; the 10 pilot sheets were backfilled from the cached
  index, manifest backed up as `manifest.jsonl.bak-20261222`).
- No generic IIIF adapter yet: NDL and Stanford parse their (different) manifests themselves. Extract the IIIF manifest
  parsing into `common/` when a second IIIF source arrives.
- **Scale of an all-Japan Konjaku crawl**: Kyoto alone (≈ 11×15 km, 3 layers) is 27 blocks ≈
  6.9k tile requests ≈ 1.9 h. All 100 pre-1937 layers is likely millions of requests — weeks at
  1 req/s against a single university researcher's server. Run `--dry-run` per region first,
  and contact the author (谷謙二) before a full crawl, not just before publishing.
- Testing: unit tests mock HTTP; acceptance tests replay recorded responses (`pytest-recording`
  / VCR, free) so CI never depends on live sites (Spec §6).

### Stage 2 — Understanding (Spec §2)

This is the hardest, most research-heavy stage — budget real iteration time here, not just
implementation time.

**Built, v1 (2026-12-07)** — `urbex understand run`, from spike §7.1's findings
(`spikes/01_understanding/README.md`):

- `understanding/tiling.py`: 1024 px crops at native scale (no API downscale → crop→page is a pure
  offset), with a labelled 100 px grid drawn *on* the crop (positions within ~10–20 px; a ruler
  margin made the model measure a margin-width off).
- `understanding/extract.py`: page-kind call per paged asset (covers / duplicate exposures get no
  POIs), POI call per crop, every reply validated into pydantic; replies cached by
  (model, prompt, image, pass). The system prompt (`prompts/poi_system.md`) names the sheet (title, year, bounds) and says to expect map vocabulary and proper names. A CJK label on a pre-1946 sheet that starts with a
  name-final character (址, 陵, 驛, ...) and doesn't end with one is reversed in code; 至〜 markers and
  symbol-less area/line names (〜町/村/鐵道/線 ...) are dropped in code as well as by the prompt —
  the model alone did both inconsistently on the first Kyoto page.
- `understanding/merge.py`: **confidence = share of passes that found the POI**, each pass over a
  crop grid shifted by half a step; not found in every pass → `needs_review` (spec §2).
  Detections link within 80 px on matching label/category/symbol, or within 20 px (one symbol's
  width) whatever they say; passes disagreeing on the `IconGroup` → `needs_review` too.
- Classification: ~35 `icon_class` values in 12 groups incl. natural features, plus a free-text
  `description` (spec §2), and `secondary_label` for a second printed caption (e.g. English).
- **Model: Opus at `--effort medium`** (spike 02, 3 runs per level): Sonnet loses half the real places,
  Haiku is unusable, low effort reverses text inconsistently, high is 2–3× slower and reads worse.
  ≈ 25 s per crop call, ≈ 20 min per full NDL sheet.
- Prompts in `understanding/prompts/*.md`; their hash is part of `stage_version`.
- LLM: `common/claude_cli.py`, the `claude` CLI on the subscription (§8), waits out usage limits.
- Future (user, 2026-12-09): replace the reading-order rules (name-final characters) with an LLM
  check — a small model, or a big one at low effort, picks the character order that makes the most
  sense — once the rules' misses are measured against it. Rules don't generalise past CJK place
  names, and miss reversals whose first character also starts real names (池蓮, 川賀鴨).
- **v2 (2026-12-17), against confident misreadings** (spikes 04–06): the model filled characters it
  could not read from names it knows (朱雀天皇陵 → 明治天皇陵) with every pass agreeing.
  - Chars-first prompt: each label is read character by character first, `?` for an illegible
    character, then the name, keeping one `?` per character it cannot reliably deduce.
  - `understanding/judge.py`: per tile (enlarged ≤1536 px, places numbered), the passes' drafts
    are shown as options; the judge picks one, or says none/unreadable with the doubted positions
    (kept as `?`, same length). 2 opus votes, sonnet on a split, nearby readable names only on a
    draft-vs-unreadable split. A kanji draft wins over a kana one; a modern character form counts
    as matching the printed one.
  - Spike 06: misreads 3 → 0 and key places read 16 → 17 of 39; stage 2 ≈ 2× the calls.
  - Spot heights and benchmarks (bare numbers, also △99.3, +7.5, 9?5) are dropped even with a
    symbol. Stage 3 must treat `?` as "any one character" (`contracts.map_annotation.ILLEGIBLE_CHAR`)
    and compare names through `common.cjk.modern_forms` (old and new character forms).
  - Reading quality falls off a cliff between 2× and 3× shrink (names ~20 px → ~15 px tall, spike
    04): the NDL scans (~3.5×) are below it; Stanford's 1:25,000 scans are well above.
  - Not adopted: the zoomed third vote (spike 03: +1 place read at ~2.9× cost); the judge covers
    most of its gain.
- **v2.1 (2026-12-17), review rate** (spike 09): 70% of a sheet's places were in review. 200 of 333
  were seen by one pass only, with nothing nearby in the other (real misses, half of them unlabelled
  symbols); 59 were seen by both but the kinds differed, 45 of them only because one pass said
  "other". Fixes: "other" is no opinion in the agreement check, and labels link through
  `common.cjk.readings_agree` (old/new forms, `?`). Accepted 141 → 184 on the sheet; with the judge,
  stage 3 gets 40 anchors instead of 31, the same median (68 → 70 m) and a smaller worst case
  (151 → 133 m). The one-pass misses are the remaining limit (see §10).
- **v2.2 (2026-12-22), recheck** (spike 10): a place some pass missed gets one more look — one call per
  tile, each such place circled, the readers' labels hidden; "present" counts as one more pass
  (`understanding/recheck.py`). Spike 10: 29 of 77 one-pass places confirmed, ~7 % false "yes" on decoys,
  kinds often off (which only sends places to review). Newly accepted places are judged in a batch of
  their own, so the first judge batch's cached replies stay valid. ~60 recheck calls a sheet + their judging.
- Not yet: the agentic crop/zoom loop below (spike §7.3 — v1 is the flat per-crop prompt), the
  review queue, reading a printed legend (the NDL sheets have none; legend is inferred).

- Reframe "fancy sandbox" concretely: not a literal VM — an **agentic tool-use loop** where the
  vision LLM gets `crop_region`, `zoom`, and `list_legend_symbols_so_far` tools and iteratively
  inspects a large scan at higher resolution before committing to a POI's pixel coordinate and
  label. Whether this beats a single flat prompt is a spike (§7.3), not an assumption.
  Prompts live as files in `understanding/prompts/`, not inline strings (CLAUDE.md, "LLM prompts").
- **Coordinate mapping is the classic bug here**: vision APIs downscale large images before the
  model sees them, and a crop has its own offset. Every coordinate the model returns is in the
  space of *what it was shown*; the extractor must map it back to full-resolution asset pixels
  (Spec §0) using the exact scale factor and crop offset of that call. Unit-test this mapping
  in isolation.
- Review queue for low-confidence POIs (Spec §2): a small local CLI/TUI is enough.
- Cost control: cache LLM responses keyed by `(image_hash, region, prompt_version, model_id)`
  so reruns during development don't re-charge; request only the regions the loop actually asks
  for.
- Testing: recorded LLM responses in CI; real-model accuracy measured only in `eval/`.

### Stage 3 — Georeference (Spec §3)

- Core technique: **control-point-based rubber-sheeting** — what Spec §3's "halfway between A
  and B stays halfway" invariant requires, and the standard technique for historical map
  georeferencing (it's what QGIS's Georeferencer does).
- Tooling: **GDAL** thin-plate-spline warp (`gdalwarp -tps` with GCPs, or the equivalent via
  `rasterio`) — free, mature, purpose-built, and it streams large rasters instead of loading
  them whole. `scikit-image`'s `PiecewiseAffineTransform` is fine for warping *point
  coordinates* (cheap) and for tests, but loads full images into memory — don't use it to warp
  full-resolution rasters on the Pi.
- QA per Spec §3: leave-one-out error per control point. Fit residuals are meaningless for TPS
  (it interpolates exactly). Leave-one-out needs enough points to be meaningful; ~6+ is a
  reasonable starting floor, to be tuned in spike §7.2.
- Control points sourced from:
  - (a) Stage-2 labels naming something still identifiable today (towns, rivers, churches),
    geocoded via **Nominatim** (free OSM geocoder; usage policy: max 1 request/sec, cache
    results — fine at this corpus size). Historical place names often fail to geocode or match
    the wrong modern place; treat geocoded points as candidates that need sanity checks (e.g.
    reject any point whose holdout error is an outlier), not ground truth. Any POI used this way
    is excluded from the diff (Spec §4).
  - (b) Manual pairing when (a) isn't enough. The Pi may be headless: prefer a browser-based
    tool (**Allmaps Editor** — free, IIIF-native, web-based) or QGIS on another machine over
    building a custom GUI. Exported points get imported as `ControlPoint(source="manual")`.
  - (c) **Existing georeferences** — some archives (NLS, Rumsey, others via Allmaps
    annotations) already publish georeferenced versions of their maps. If one exists, import
    its control points instead of re-deriving them (research spot §6.7).
- Whether an automatic old-vs-modern shoreline/river feature-matching pre-pass can reduce the
  manual-pairing burden is an open research question (§6.3), not an assumption to build on.

#### Plan: control points under uncertainty (agreed 2026-12-09)

A name *proposes* a control point; only **geometric agreement with the other points accepts it**.
Uncertainty is carried to stage 4, never hidden.

**Two roles for POIs.** Stage 2 output splits into:
- *anchors*: places that exist today and are matched to a modern feature. They drive the warp
  and are never reported as lost (circular otherwise).
- *lost candidates*: everything else. They are warped and passed to stage 4, which checks them
  against today's map within their uncertainty radius.

A POI starts as neither; stage 3 promotes a few to anchors, and the rest stay candidates.

1. **Rough placement (prior), from whichever is available, best first.** It must not *require*
   printed corner coordinates: very old sheets, crops and NDL strip photos often lack them.
   - corner lat/lon printed on the frame (Tokyo datum → convert; ≈ 400 m off WGS84 in Kyoto);
   - an existing georeference (Konjaku tiles, Allmaps, archive metadata);
   - the sheet index: title/sheet name → the known sheet grid;
   - the area the run was launched for (e.g. the pilot bbox);
   - none: geocode only *unique* names over a wide region, and let the position check find
     the consistent cluster. This needs more inliers before it is trusted.
2. **Candidate anchors.** Each candidate must meet all of the following:
   - found by both passes;
   - label of 2+ characters;
   - searched under the printed label, the label in modern character forms (驛→駅, 學→学,
     黑→黒), the model's `known_as`, and historical/former names (Wikidata, Japanese historical
     place-name datasets — to check);
   - searched only inside the prior's area plus a margin;
   - category agrees with the modern feature's type (temple ↔ Buddhist place of worship in OSM).

   Names common enough to repeat inside the area (八幡神社, 地藏堂) are never accepted on the
   name alone.
3. **Position check (RANSAC).** Repeatedly fit a rigid/similarity → affine transform for the
   whole sheet on random candidate subsets, and keep the largest mutually consistent set.
   Homonyms, misreads and LLM noise land hundreds of metres off and drop out. Each candidate
   records accepted/rejected and why.
4. **Symbol-only POIs** (卍 or ⛩ or ✝ with no label) cannot be geocoded by name.
   - *As anchors*: only after step 3, matched to the nearest modern feature of the same kind,
     and only if it is unambiguous: exactly one candidate within the radius, and the
     second-nearest much farther away (ratio test). In dense areas (central Kyoto temples) most
     will fail this test, and that is fine.
   - *As lost candidates* (their main use): no same-kind modern feature within the radius →
     stage 4 reports a "missing" candidate.
5. **Preferred anchor kinds**:
   - triangulation points (GSI publishes exact coordinates);
   - old temples and shrines, bridges, stations, rail junctions, river confluences.

   Avoid channelised rivers, coastlines and redeveloped areas.
6. **Warp.** A smoothed thin-plate spline, only where anchors support it. Away from anchors, fall
   back to the sheet-wide transform. Each POI's `uncertainty_radius_m` grows with distance from
   the nearest anchors and with their leave-one-out error.
7. **Gates.** If a sheet has too few anchors or high leave-one-out error, it goes to review and
   produces no "missing" claims. Stage 4 says "missing" only when no matching feature exists
   within the radius; otherwise it says "unclear".
8. **Independent checks**:
   - the NDL photo warp vs the Konjaku tiles of the same area (error measured against an
     independent georeference);
   - cross-edition agreement (1892 / 1922 / 1928);
   - the synthetic × lands on its true lon/lat.
9. **Hand-paired evaluation set.** About 15 points on one Kyoto sheet, paired by a human in
   Allmaps Editor. This is a *test fixture* (like `ground_truth_momoyama.json`), not a pipeline
   step: it measures the automatic pipeline and sets its acceptance threshold. Stage 3 also
   imports manual pairs (source b) as a per-sheet fallback for sheets that fail the gates.

#### Built, v1 (2026-12-17) — `urbex georef run`

From spike 07, steps 1–7 of the plan above except the TPS (not better on a survey sheet) and
symbol-only anchors:
- Prior: `--prior` / `URBEX_GEOREF_PRIOR_BBOX` (default: the ~35 km Kyoto region; spike 07 found it
  as good as the printed corners).
- Gazetteer (2026-12-22): a Geofabrik extract read offline (`common/osm_extract.py`, pyosmium), the
  default since every public Overpass instance was at capacity or down for 5 days. Same selection as
  the Overpass queries (`osm.selected`); on spike 07's area 6,733 of 6,748 features shared, identical
  fit (31 anchors, 68 / 110 / 151 m). Missing vs Overpass: relations that are not areas (old highway
  routes such as 京街道). Fallback `URBEX_OSM_EXTRACT=""`: `common/osm.py`, six Overpass queries per
  0.1° grid cell, cached; partial answers rejected; overpass-api.de within its usage policy, its robots
  rule read as aimed at crawlers (decision 2026-12-17).
- A contained name (東福寺 in 東福寺本堂) matches only when the OSM kind fits the POI's class (spike 08:
  清閑寺 vs the underpass 清閑寺横断地下道); `common.osm.KINDS_OF_ICON_CLASS` is the shared class → kind map.
- Gates: ≥6 anchors and leave-one-out p90 ≤ 300 m, else `low_confidence`. Radius per POI: LOO p90 +
  5 cm per metre to the nearest anchor (provisional, §6.4). Tile sources (Konjaku) are adopted as
  `source_provided` / `unverified`.
- On spike 07's sheet: 31 anchors, 68 m median / 110 m p90 / 151 m worst against the printed corners
  (acceptance test `tests/acceptance/test_georeference.py`, on a fixture of that sheet).
- **The 10 pilot Stanford sheets (2026-12-22)**, prior = the sheets + ~5 km: 7 `ok` (7–37 anchors,
  leave-one-out p90 124–226 m), 3 `low_confidence` (京都近傍 3/4, 奈良近傍 6: 4–5 anchors). Every sheet's
  places land inside its own catalogue frame (+500 m), a coarse check only. With the first Kyoto-only
  prior, the Osaka/Nara sheets lay mostly outside it and 3 failed: the per-sheet prior from Stanford's
  index bounds (§10) would remove this hand-set box.

#### v2 (2026-12-22): per-sheet prior and printed-frame check

- Prior: a sheet with a `catalogue_extent` is searched in its own frame + 0.01° (`georeference.sheet_prior`);
  the run's box is the fallback. On the 10 pilot sheets the anchors did not change (same counts and p90s).
- **Frame check** (`georeference/frame.py`): the fit predicts where the catalogue's corners are; near each, the
  thick printed border is found, then the frame line closest inside it (85–420 m in); the strip is sheared by
  the scan's lean (measured, ±1.5 %; the fit's own rotation was ~1° off on 京都近傍 7), tried at several ink
  levels; a frame must have equal opposite sides (≤0.6 %) and the catalogue's aspect (≤1.5 %). On 京都近傍 7
  the corners came within ~2 px of the hand-measured ones.
- Found on 8 of 10 sheets (not 大阪近傍 1 or 京都近傍 3). Fit error against the frame, median / max over a 5 × 5
  grid: 54–159 m / 121–337 m (max at the frame corners). The radii already in use (LOO p90 + growth, median
  173–298 m on the `ok` sheets) are larger than what the frame measures, so they are conservative. Two
  `low_confidence` sheets are placed well by this measure: 奈良近傍 6 (117 m median) and 京都近傍 4 (159 m; its LOO p90
  is 3,170 m from one bad anchor).
- Gate: a median frame error > 300 m → `low_confidence`; each POI's radius ≥ the error measured at its pixel.

#### Spike 07 result (2026-12-17): the plan works on a real sheet

`spikes/07_sheet_georef/`: Stanford's 京都東南部 1:25,000 sheet, production stage 2, then steps 2–5
of the plan above against OSM. 32 anchors from 141 accepted places; fitted vs printed corners:
**68 m median, 158 m worst**, identical with no corner coordinates (a ~35 km "around Kyoto" prior).
The judge (92 → 68 m), the common-name rule (118 → 68 m) and `?` wildcards (76 → 68 m) all help.
A smoothed TPS does not beat the affine on a survey sheet (LOO 107 vs 110 m): affine first, TPS
only where residuals show real distortion. Next: build `georeference/` from this spike.

### Stage 4 — Diff / overlay (Spec §4)

- Modern reference POI layer: **OpenStreetMap** (free, and already contains many ruins/historic
  features — `historic=ruins`, `historic=archaeological_site`, etc. — which is exactly the
  "is this already publicly documented" check the project needs). Query via the public Overpass
  API for small areas (it has rate limits; be polite), or a regional Geofabrik extract for bulk
  areas (size it against the Pi's disk first). Google Places is the paid alternative — §8.
- `category_map.py`: the explicit legend-class → OSM-tag mapping Spec §4 requires (research
  spot §6.8). Start small and hand-written; grow it per map style.
- Classify per Spec §4's `status` field by nearest-neighbor search within each POI's
  `uncertainty_radius_m`.
- Modern imagery for visual overlay and (later) terrain diffing: see §8 — not every "free"
  satellite tile source allows this use.
- Terrain-change highlighting (water/forest polygon diffing) is secondary per Spec §4 — a
  stretch goal that doesn't block the core POI pipeline.
- Output: GeoJSON + a minimal static Leaflet/MapLibre HTML page (OSM tiles) to look at results
  without building a real app.
- **Built, v1 (2026-12-22)** — `urbex diff run`: per POI, in order: `control_point`; `unclear` if outside the
  map frame (the frame stage 3 found, else the catalogue's corners through the fit + 350 m: the printed legend
  and margin names were "missing" before); matched by name within 2 × radius; `unclear` with no comparable
  kind or neither label nor symbol; matched by kind within the radius; else `missing_in_modern`, priority 1
  sites / 2 transport / 3 terrain — withheld (`unclear`) when the fit is not `ok`. `new_in_modern`: unmatched
  features of a mapped kind inside the footprint (~2,000 a sheet: kept in the per-map files only). Distances
  to a feature's extent. Output: `<hash>.json` + `.geojson`, `all.geojson`, `index.html` (Leaflet + OSM tiles,
  missing places listed with a crop of the old sheet). Acceptance test on spike 07's sheet reproduces spike 08
  (22 accepted places missing, the battery and the tram stop among them).
- First run, 10 sheets (v8 annotations, before the recheck): 589 missing (75 confirmed + 169 unconfirmed at
  priority 1, 3 + 3 transport, 130 + 209 terrain), 718 matched, 126 anchors, 1,743 unclear. Confirmed priority-1
  finds include 鶴床午砲台 (the noon-gun battery, now read in full), 豐國廟, 大石良雄宅跡, 惟喬親王墓, メリヤス會社
  (a knitwear mill). Rural sheets (京都近傍 14, 奈良近傍 1) give many temples and shrines 0.5–3.5 km from any
  mapped one: likely OSM gaps, not losses (§10).
- **Preview, spike 08 (2026-12-17)**: on spike 07's sheet, 22 accepted places of a comparable kind have
  nothing of that kind within the 217 m radius today, among them a noon-gun battery (鴨?午砲台) and a
  vanished tram stop (御陵, 640 m from today's station). Lessons for the stage: most terrain
  "losses" are OSM gaps (31 peaks mapped vs ~90 on the sheet); "same kind nearby" proves little in a
  dense city (2,069 temples in the area); match a contained name only within the same kind.

## 5. Cross-cutting

Requirements are Spec §6 (logging, testing, config, error-handling). Tool choices beyond §0's
stack: `pytest-recording` for HTTP replay, a hand-rolled recorded-response fixture for LLM calls
(the LLM client is called through one function, so a fixture that swaps it is trivial).

## 6. Research spots

1. **Licensing/ToS survey** of candidate map archives — scraping permission, and separately,
   the licensing status of *derivative* (warped/annotated) outputs (e.g. Rumsey's are largely
   CC BY-NC-SA — fine for a personal project, matters if anything is ever published). Do this
   before writing the first adapter, not after.
2. Accuracy of **agentic crop/zoom tool-use** vs a flat single-shot vision prompt for
   pixel-precise POI localization on dense antique maps.
3. Automatic **old-vs-modern feature matching** (shorelines, rivers) to reduce how many manual
   control points stage 3 needs per map.
4. **Uncertainty propagation**: how confidence/error at stage 2 (label extraction) and stage 3
   (holdout error) should combine into the `uncertainty_radius_m` used by stage 4.
5. **Historical/antique-font OCR quality**: is a general vision LLM enough, or does
   handwritten/antique lettering need a specialized model (e.g. Transkribus-style) as a second
   opinion for low-confidence labels?
6. **Storage format at scale**: flat JSON/GeoJSON files are fine for dozens of maps; revisit
   (SQLite+SpatiaLite being the natural next step, still free) once the corpus grows past that.
7. **Existing georeferences**: which target archives already publish GCPs/georeferenced
   versions (NLS, Rumsey, Allmaps annotations over IIIF), and in what format — could remove
   most of stage 3's manual work for those sources.
8. **Legend-class → OSM-tag mapping**: what vocabulary old map legends actually use for
   ruins/mills/chapels/etc. across eras and languages, and how cleanly it maps onto OSM tags.

### 6.1 results — pilot: Japan, pre-1937 army survey maps (surveyed 2026-12-06)

Pre-1937 only: from ~1937 the army survey (陸地測量部) deliberately falsified published sheets
(戦時改描 — military sites and factories redrawn as fields/parks or blanked), which would create
false "missing POI" signals. Japanese maps of this era also use the Tokyo Datum: a ~400–500 m
uniform offset from WGS84 that the georeference must absorb (an affine fit should, not TPS).

| Source | Automated access | Verdict |
|---|---|---|
| mapwarper.h-gis.jp (Japan Map Warper) | robots.txt disallows every map page, image, export and the API (`Disallow: /maps/*`, `/*`); JS-only SPA | **No** — manual browsing only |
| NDL Digital Collections (dl.ndl.go.jp) | robots allows `/api/iiif/`; NDL Search SRU/OpenSearch API for discovery | **Yes, but tiny**: 281 digitized army topo sheets, only 4 internet-public — 京都近郊 東南/東北/西北/西南部, 1:10,000, 1928, Public Domain Mark, 10 IIIF images each (4094×2807). The other 277 are NDL-premises-only |
| 今昔マップ on the web (ktgis.net, 谷謙二, Saitama Univ.) | No robots.txt; tile service explicitly offered for external apps (`/kjmapw/kjtilemap/{dataset}/{era}/{z}/{x}/{y}.png`, TMS y-origin SW, z8–16) | **Yes — primary for scale.** Condition: show 「今昔マップ on the web」 on screen; the author asks to be contacted for any public release (kjmap@ktgis.net). Tiles are already aligned to web maps, pre-1937 eras for Tokyo, Chūkyō, Keihanshin, Sapporo, Sendai, Hiroshima, Fukuoka, … No map legend (sheet margins are cropped) |
| Stanford (purl/stacks IIIF) | robots allows; EarthWorks/SearchWorks search is behind a JS bot check, but each series' index map is a plain download (`stacks.stanford.edu/file/druid:<index>/index_map.geojson`: every sheet with its IIIF manifest; 1:25,000 Japan 1915–1942 = 1122 sheets, 652 scanned) | **Yes (2026-12-14), built 2026-12-17** (`urbex retrieve stanford`) — discovery through the index maps; dates from each sheet's margin note (catalogue: series range only). Public domain, ~14600×11200 px scans (≈3.5× NDL's), printed frame lat/lon. Gaihōzu: army maps, pre-1937 survey with later revisions — check each sheet's dates |
| David Rumsey | Crawl-delay 500 s, exports disallowed | **No** |
| GSI old-map services (kochizu/mapps.gsi.go.jp) | Hostnames no longer resolve | Re-check for a successor service later |

Pilot area: **Kyoto, ~1922–1935** — the 4 NDL 1:10,000 sheets (full sheets *with* legend, for
stage 2) overlap Konjaku's Keihanshin 1922–23 and 1927–35 tile eras (already aligned, an
independent reference for checking stage 3's georeference).

## 7. Experimentation spots (spikes — Phase 1, before building any general framework)

Throwaway code in a `spikes/` scratch area (not under `src/`, not held to the full test bar).
Their job is to answer questions and validate Spec §0–§4 against real data.

1. One real historical map image → multimodal LLM structured extraction of its legend + a
   handful of POIs. Measure accuracy and per-image cost.
2. One old map, 6–10 hand-picked control points, GDAL TPS warp → visually inspect the overlay
   against modern imagery; compute leave-one-out error to calibrate the low-confidence
   threshold.
3. Same image as 1, agentic crop/zoom loop vs flat prompt → compare pixel error on POI
   localization (needs hand-labeled ground-truth POI positions for that one image).
4. **Full toy pipeline, one map, end-to-end** — validates that the contracts in Spec §0–§4 fit
   real data shapes before any stage gets generalized.

**Kept reference test — synthetic × map** (`spikes/02_synthetic_cross/`, acceptance tests in
`tests/acceptance/test_understanding.py`): a GSI-tile window with fake terrain and one drawn × at
an exactly known pixel and lon/lat. Unlike the other spikes it is *not* throwaway: it is the one
input where every stage's answer is known exactly, so it grows with the pipeline — stage 2 must find
the × (done: ~5 px ≈ 10 m), stage 3 must warp it back onto the true lon/lat (overlay check), stage 4
must flag it as missing (no modern counterpart) while ignoring the real modern symbols around it.

## 8. Paid-vs-free decision log

| Decision point | Recommendation | Paid alternative (flagged, not default) |
|---|---|---|
| Map legend/POI/label extraction | `claude -p` CLI on the existing Claude subscription (decided 2026-12-07; images sent as base64 blocks via `--input-format stream-json`, verified working). No per-token cost, but shares the interactive usage quota | Anthropic API key (pay-per-token) if quota becomes the bottleneck |
| Historical map discovery/download | Free archives (Rumsey, LoC, NLS, Gallica, Europeana, TopoView), via IIIF where available | Some commercial map libraries gate high-res downloads — evaluate per-source, don't default to them |
| Modern POI reference layer | OpenStreetMap via Overpass (robots-allowed instances only) / Geofabrik extract (free) | Google Places API — paid, and its ToS restricts caching/storing results, which a diff pipeline inherently does; avoid |
| Geocoding historical place names | Nominatim (free, 1 req/s, cache results) | Google Geocoding API — paid, better fuzzy matching, same caching restrictions |
| Modern imagery (overlay, terrain diff) | Sentinel-2 (Copernicus, free, ~10 m resolution — coarse but genuinely free to download and analyze) | High-res satellite (Google, Mapbox, Esri World Imagery): sharper, but the free tiers' terms generally permit *display* only, not downloading tiles for analysis — check terms before using any of them in the diff, not just the viewer |
| Orchestrator | Custom thin CLI (+ cron/systemd timer if scheduled) | Prefect Cloud / Dagster Cloud — hosted, paid, not needed at one-Pi scale |
| Viewer | Static Leaflet/MapLibre + OSM tiles (respect the OSM tile usage policy — fine for personal use, not for a public high-traffic site) | Mapbox / MapTiler — paid past free tier |
| CI | GitHub Actions free tier | — (sufficient at this project's scale) |

## 9. Implementation phases

- **Phase 0 — Scaffold**: repo structure, `pyproject.toml`/`uv`, ruff+mypy config, pre-commit,
  CI skeleton, `common/` (logging, config), `cli.py` boundary, `CLAUDE.md`, GDAL dependency
  decision (§0). No pipeline logic.
- **Phase 1 — Spikes** (§7) + research spot §6.1 (licensing). Outcome: Spec amended where real
  data contradicted it; go/no-go on the agentic loop; first target archive chosen.
- **Phase 2 — Retrieval**: framework + NDL and 今昔マップ adapters, manifest/storage, full tests.
  *Done for the Kyoto pilot (2026-12-06); taken ahead of the Phase 1 spikes because the spikes
  needed real maps. The spikes now run on the stored Kyoto sheets.*
- **Phase 3 — Understanding**: schema + prompt + coordinate mapping + response caching, approach
  chosen by spike §7.3; review queue.
  *v1 built (2026-12-07): claude CLI on subscription, grid-on-crop positions (spike §7.1),
  multi-pass confidence, reply cache. Not yet done: zoom-in refinement (§7.3), review queue.
  Not adopted (2026-12-27): zoom-in refinement (spike 12). A 3× crop asked for the symbol's centre takes the
  median error of height POIs from ~45 m to ~27 m, but the p90 (150–260 m) and the radius (~270 m) stay put. It
  isn't worth one extra call per POI. Stage 3's names shift is kept: with no shift, missing went 534 → 555.*
- **Phase 4 — Georeference**: GDAL-based warp, control-point model (geocoded + manual import),
  leave-one-out QA.
  *v1 built (2026-12-17): names → OSM → RANSAC + affine, LOO, gates, warped POIs (§4 Stage 3). Frame fit
  added 2026-12-26 (§10). Not yet: raster warp (not needed for the diff), manual control points, symbol-only
  anchors.*
- **Phase 5 — Diff**: category mapping, OSM-based comparison, GeoJSON output, minimal viewer.
  *v1 built (2026-12-22): `urbex diff run` (§4 Stage 4). Second source added 2026-12-25: GSI's map symbols
  and temple/shrine names (`common/gsi.py`, spike 11): 196 places matched by GSI, missing 656 → 553 over the 10
  sheets (京都近傍 14: 163 → 124, its missing temples/shrines 56 → 17); the five headline finds stay missing.
  Caveat: 179 of the 196 are kind-only temple/shrine matches, which in a dense city can be chance (priority 1
  confirmed: 154 → 79; measured 2026-12-26, see `weak_match` below). Mountains added 2026-12-26: GSI's mountain/pass names and its surveyed heights
  (triangulation points, benchmarks, spot heights), matched to a mountain's printed height ±5 m within its radius
  (≤ 600 m): missing 553 → 457, mountains/passes 356 → 260 (京都近傍 14: 124 → 89). Chance, with every place moved
  3 km: 1 of 294. Not yet: terrain-change diffing.*
- **Phase 6 — Orchestrator**: `run-all`, Spec §5 skip logic, end-to-end acceptance test on the
  spike §7.4 map as a fixture.
- **Phase 7 — Hardening**: cost/caching pass, docs pass, a second and third site adapter to prove
  the "individualize only the per-site part" claim (Spec §1) holds up.

### Scaling stage 2: estimate and plan (2026-12-17)

- Measured (spike 07): ~100 calls/hour while running; a Claude session limit after ~80–130 calls in
  one 5-hour window, shared with interactive use. A Stanford sheet at half size ≈ 210 calls
  (126 reading + ~80 judge + 1 dating) ≈ 2 h of model time.
- Kyoto pilot box: 20 sheets in Stanford's 1:25,000 index, 10 scanned → ~2,100 calls ≈ 21 h of model
  time, 3–5 nights at one session window per night or two. ~90 MB of images.
- Plan: retrieve and date all 10 (10 calls); then `urbex understand run --source stanford --until
  07:00` each night. It waits out usage limits itself, stops before the deadline, and the next night
  replays the cache and continues. Stage 3 runs right after each sheet (no model calls).
- All of Japan (652 scanned sheets) would be ~135,000 calls: not on the subscription. Cheaper levers
  first (7 of a sheet's 63 tiles per pass lie wholly in the margin: −11%; sea on coastal sheets),
  then an API key if it ever comes to that (§8).

## 10. Open decisions (yours, not blocking the plan above)

- ~~Per-sheet prior from Stanford's index bounds~~ and ~~stage 2 one-pass misses~~ — done 2026-12-22
  (`catalogue_extent`, frame check; recheck).
- ~~Fit Stanford sheets from their frame~~ — done 2026-12-26 (spec §3 amended, `georeference/frame_fit.py`).
  All 10 Stanford sheets now fitted from their frame; 京都近傍 4 and 京都近傍 3 `low_confidence` → `ok` (4 names
  each, LOO p90 144 / 98 m). The frame was first missed on 2 sheets, fixed 2026-12-26 in `frame.py`: frame
  lines printed light (only ink below grey 170–180) and the scanner's grey margin taken for the border at those
  levels. Now a grey level per edge when one level for the whole frame fails, a border at most 40 m wide, and
  bands wider than that ignored when straightening the scan's lean; the 8 sheets found before give identical
  corners. 京都近傍 3: 0 → 64 missing (18 priority 1), 15 height matches confirming the fit; 大阪近傍 1: radius
  median 344 → 216 m, 44 → 63 missing. All sheets: missing 451 → 534, priority 1 157 → 189. Measured:
  - The corners fit an affine to 2–9 m, but features lie a consistent ~40 m south of the frame alone on all 8
    sheets with a frame, symbols as much as labels: a datum or stage 2 position bias, cause unresolved. So the
    names set the position (median offset), the frame the rest.
  - 179 POIs with a name or height match: median distance to their feature 85 → 65 m (triangulation points
    78 → 58 m), closer under the frame fit 58 % of the time.
  - The hoped-for smaller radius did not come: covering the same 89 % of those survivors takes as large a
    radius as before (~270 m median). The tail is where stage 2 puts a place on the sheet (label offsets,
    reading positions), not the fit. So chance kind matches are not reduced by this.
  - Stage 4 on the 10 sheets: name matches 85 → 91, height 130 → 133, weak matches 133 → 112, missing 457 → 451
    (京都近傍 4 newly 26; the already-`ok` sheets −32).
- ~~Whether the frame check may lift a `low_confidence` sheet~~ — settled by the frame fit (above).
- OSM gaps in rural areas: "missing" temples and shrines km from any mapped one are mostly unmapped, not
  lost. ~~Density flag~~ done 2026-12-23 (`likely_osm_gap`: < 30 mapped features within 1 km; 274 of 656
  missing flagged, 105 of 163 on rural 京都近傍 14). ~~Second source~~ done 2026-12-25: GSI's vector tiles (Phase 5).
  Google Places was ruled out: its terms forbid building a dataset from it or showing it on a non-Google map.
  **Rural results matter a lot to the owner** (2026-12-23): weigh rural recall when choosing between options.

Next steps found 2026-12-26 (stage 4, not yet decided or done):
- ~~Kind-only matches may hide real losses~~ — measured and handled 2026-12-26. 433 temples/shrines on the 8 `ok`
  sheets, every place moved 3 km in 4 directions for chance: 77 % matched (any source) vs 31 % by chance (dense,
  ≥ 30 within 1 km: 84 vs 37 %; 京都近傍 7: 87 vs 53 %). Estimated ~46 real losses hidden behind chance kind
  matches, against 101 visibly missing. GSI-only matches: 27 % vs 9 % chance for temples, so GSI adds real signal.
  - Shrinking the radius loses more than it finds in every density band (half the radius: ~18 more losses
    found, ~70 survivors called missing). A density formula (1 − e^(−n r²/10⁶)) predicts chance badly
    (dense: 89 % predicted, 37 % measured): temples cluster.
  - Names don't separate them either: only 61 of 433 have a legible label, and "matched to a differently named
    temple" is often the same place under another name (大佛 / 方廣寺, 獅々窟寺 / 獅子窟寺).
  - What works: distance. Kind matches in the inner quarter of the radius are ~4 % chance, the outer half ~30 %.
    So a priority-1 kind match beyond half its radius on an `ok` fit is now `weak_match` (spec §4): still matched,
    listed on the review page after the missing places. 133 on the 8 sheets, holding ~27 of the ~46 hidden losses.
- ~~GSI mountain names~~ — done 2026-12-26 (Phase 5). Names alone would have matched only 8 of 356: 315 missing
  mountains have no label, they are triangulation points and spot heights, matched by height instead. Left over:
  - The height is parsed from stage 2's free-text symbol/description. A `height_m` field in stage 2's schema would be
    cleaner, but changing the prompt re-reads every sheet (~2,100 calls): fold it into the next stage 2 re-run.
  - 禪 → 禅 added to `common.cjk`'s old-to-new table (禪定寺峠 matched GSI's 禅定寺峠 only by kind); other
    missing pairs will show up the same way.
  - 260 mountains/passes are still missing: most have no height that could be read, or GSI's point lies elsewhere.
- ~~Check the review page~~ — done 2026-12-26 with headless Chromium (README, "Environment on the Raspberry Pi"):
  the 14 MB page loads in a few seconds, no script errors, 590 list entries (457 missing + 133 weak) all with
  crops, popups and filters work, the layout stacks on a phone-width screen.
- ~~How many missing places are really lost?~~ — measured 2027-01-01 (spike 13): 40 of the 189 priority-1 missing
  places reviewed against today's GSI map and aerial photo. 28 misread by stage 2 (70 %, 95 % 55–82 %), 10 gone,
  2 still there. Both passes agreeing doesn't help (15 of 20 agreed readings misread); common symbols (shrine,
  temple, school) are the ones invented (24 of 27), rarer ones (cemetery, factory, hospital, police) hold up (7 of 8
  gone). Next: a symbol-check pass on the missing list with the legend examples, scored against these 40 verdicts.
  Tested 2027-01-01 (spike 14): the model, not told stage 2's kind, lists the symbols in a ring on the old sheet
  beside lettered legend examples. It dropped 25 of 26 misreads and kept 10–11 of 12 real places (two runs);
  on 30 close kind matches with no name it kept 24, and 2 of the 6 drops were stage 2's kind being wrong.
  Predicted missing list: ~50 places, ~90 % real, for ~190 calls. Proposal: a stage 4 check that reclassifies on
  another kind's symbol, with named places passing on their name.
  Built 2027-01-01 (`diff/symbol_check.py`, §4): 283 places checked on the 11 sheets (~220 new calls, ~25 min; spike
  14's replies reused from its cache). Missing 555 → 492; priority-1 missing 189 → 147, of which 48 not seen on the
  old sheet (hidden) and 99 listed: 41 confirmed, 40 reclassified, 9 named, 9 of kinds without a legend symbol.
  Weak matches 105 → 82, 60 listed. The list is twice the predicted ~50: the 40 reclassified places still missing
  are mostly rarer kinds read as a temple or shrine (hospital 14, factory 8, office 7, cemetery 7), the kinds that
  held up in spike 13 (7 of 8 gone), but not yet reviewed.
- Housekeeping: `data/raw/manifest.jsonl.bak-20261222` (pre-`catalogue_extent` backfill) can go once trusted.

- ~~Pilot region/era~~ — decided 2026-12-06: Japan, pre-1937 army survey maps; see §6.1 results.
  Kyoto first, then every region the sources cover.
- When/how to run the all-Japan 今昔マップ crawl (see §4 Stage 1 scale note) — ideally after
  asking the author.
- Target size of the v1 corpus (a handful of maps vs. hundreds — affects whether §6.6's storage
  question needs solving now or later, and how much disk the raw corpus needs).
- Whether OSM coverage is good enough for the target region's POI density, or whether a
  secondary modern-data source is needed for stage 4.
- Whether the viewer stays local-only or gets hosted somewhere (hosting changes the tile-usage
  terms in §8).
- ~~Which multimodal LLM provider~~ — decided 2026-12-07: Claude via the `claude` CLI (§8). The
  model tier (Sonnet vs Opus) is still decided by spike §7.1's accuracy numbers.
