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

## 2. Repo layout (proposed)

```
src/urbex_mapping/
  common/            logging.py, config.py (pydantic-settings), geo.py, http.py — errors.py only once a caller needs to branch on a custom exception
  retrieval/         base.py (BaseMapScraper ABC + registry), iiif.py, sites/<site>.py, storage.py
  understanding/     schema.py, extractor.py (LLM tool-use loop), prompts/, review_queue.py
  georeference/      control_points.py, warp.py, validate.py
  diff/              category_map.py, overlay.py, report.py
  orchestrator/      pipeline.py, manifest.py
  cli.py             the only boundary layer: typer entrypoint, catch-all + logging lives here
data/
  raw/<source>/...   as-downloaded, immutable, gitignored
  processed/         unified per-stage artifacts, gitignored
  fixtures/          small checked-in samples for tests (incl. recorded HTTP/LLM responses)
tests/unit/, tests/acceptance/
eval/                manual, live-LLM quality harness — not run in CI (Spec §6)
docs/                SPEC.md, this file, ADRs for non-obvious decisions (e.g. "why TPS over affine")
.github/workflows/   lint-and-test.yml
```

One entrypoint layer only (`cli.py`). An earlier draft had both `cli.py` and per-stage
`scripts/` wrappers — two boundary layers doing the same job.

## 3. Data contracts between stages

Schemas and their invariants are specified in Spec §0–§4 (`RawMapAsset`, `MapAnnotation`,
`GeoreferencedMap`, `MapDiff`), each a `pydantic.BaseModel` serialized to JSON, with the final
`MapDiff` as GeoJSON so it's viewable directly in QGIS or a plain Leaflet/MapLibre page.

## 4. Stage detail (tooling, per Spec §1–§4)

### Stage 1 — Retrieval (Spec §1)

- `BaseMapScraper`: `discover() -> list[AssetRef]`, `fetch(ref) -> bytes + metadata`,
  `normalize(ref) -> list[RawMapAsset]` (a list because one PDF yields one asset per page,
  Spec §1). A subclass per site implements only `discover`/`fetch` — everything else is shared.
- **IIIF first**: most of the archives below (Library of Congress, David Rumsey, National
  Library of Scotland, Gallica, Europeana) publish their images via the IIIF Image/Presentation
  APIs. One generic `IIIFScraper` likely covers several sites with only a manifest-URL
  discovery step per site — that's the "shared utils, individualize only the site navigation"
  goal in its strongest form. IIIF also serves arbitrary regions/sizes, which stage 2's
  crop/zoom loop can use directly instead of downloading full-resolution files up front.
- Shared utils: polite rate-limited HTTP (retry/backoff, robots.txt respect, identifying
  user-agent), content-hash dedup, PDF→image rasterization (`pypdfium2`, free), manifest writer.
- Starting candidate archives (real, long-standing — check licensing before scraping, §6.1):
  David Rumsey Map Collection, USGS historical topographic map collection (TopoView), Library
  of Congress Geography & Map Division, National Library of Scotland maps, Gallica (BnF),
  Europeana. OldMapsOnline is worth evaluating as a *discovery* layer across many archives
  rather than a source itself.
- Testing: unit tests mock HTTP; acceptance tests replay recorded responses (`pytest-recording`
  / VCR, free) so CI never depends on live sites (Spec §6).

### Stage 2 — Understanding (Spec §2)

This is the hardest, most research-heavy stage — budget real iteration time here, not just
implementation time.

- Reframe "fancy sandbox" concretely: not a literal VM — an **agentic tool-use loop** where the
  vision LLM gets `crop_region`, `zoom`, and `list_legend_symbols_so_far` tools and iteratively
  inspects a large scan at higher resolution before committing to a POI's pixel coordinate and
  label. Whether this beats a single flat prompt is a spike (§7.3), not an assumption.
  Follow the `add-llm-prompt` skill's YAML-prompt convention, not inline prompt strings.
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

## 8. Paid-vs-free decision log

| Decision point | Recommendation | Paid alternative (flagged, not default) |
|---|---|---|
| Map legend/POI/label extraction | Multimodal LLM API (accepted paid spend) | — |
| Historical map discovery/download | Free archives (Rumsey, LoC, NLS, Gallica, Europeana, TopoView), via IIIF where available | Some commercial map libraries gate high-res downloads — evaluate per-source, don't default to them |
| Modern POI reference layer | OpenStreetMap via Overpass / Geofabrik extract (free) | Google Places API — paid, and its ToS restricts caching/storing results, which a diff pipeline inherently does; avoid |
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
- **Phase 2 — Retrieval**: framework + IIIF adapter + one real site, manifest/storage, full tests.
- **Phase 3 — Understanding**: schema + prompt + coordinate mapping + response caching, approach
  chosen by spike §7.3; review queue.
- **Phase 4 — Georeference**: GDAL-based warp, control-point model (geocoded + manual import),
  leave-one-out QA.
- **Phase 5 — Diff**: category mapping, OSM-based comparison, GeoJSON output, minimal viewer.
- **Phase 6 — Orchestrator**: `run-all`, Spec §5 skip logic, end-to-end acceptance test on the
  spike §7.4 map as a fixture.
- **Phase 7 — Hardening**: cost/caching pass, docs pass, a second and third site adapter to prove
  the "individualize only the per-site part" claim (Spec §1) holds up.

## 10. Open decisions (yours, not blocking the plan above)

- Pilot region/era for the first real map (shapes which archive to target first).
- Target size of the v1 corpus (a handful of maps vs. hundreds — affects whether §6.6's storage
  question needs solving now or later, and how much disk the raw corpus needs).
- Whether OSM coverage is good enough for the target region's POI density, or whether a
  secondary modern-data source is needed for stage 4.
- Whether the viewer stays local-only or gets hosted somewhere (hosting changes the tile-usage
  terms in §8).
- Which multimodal LLM provider/model for stage 2 — decided by spike §7.1's accuracy and cost
  numbers, not up front.
