# urbex_mapping — spec

Requirements and contracts, by functional area. This is the stable "what/why" — numbered
sections that code and `docs/ROADMAP.md` cite back to (e.g. "spec §2"). Tool choices,
sequencing, and open decisions belong in `ROADMAP.md`, not here; this file shouldn't need to
change just because an implementation detail does.

## §0 Conventions shared by all stages

- **Coordinates**: every modern-world coordinate is WGS84 (EPSG:4326), stored in `(lon, lat)`
  order — the order GeoJSON (RFC 7946) mandates. Never `(lat, lon)`.
- **Pixel coordinates**: always in the full-resolution pixel space of the `RawMapAsset` image
  they refer to, origin top-left — never in the space of a downscaled or cropped copy that was
  shown to a model.
- **Provenance**: every artifact a stage writes records the `content_hash` of each input
  artifact it was built from and the `stage_version` that built it (code version plus, where
  relevant, prompt version and model id).

## §1 Retrieval

- Given a site, must produce zero or more `RawMapAsset` records without needing changes to
  shared code — only a per-site `discover()`/`fetch()` implementation.
- A `RawMapAsset` is immutable once written: `source_id`, `source_url`, `local_path`,
  `content_hash`, `mime_type`, `license_note`, `retrieved_at`, `parent_hash` (set when the
  asset was derived from another one — see next point; otherwise null).
- One `RawMapAsset` = one raster image. A multi-page source (e.g. a PDF atlas) yields one asset
  per rasterized page, each with `parent_hash` pointing at the original file's hash.
- Must deduplicate by content hash, not by URL (the same map image can appear at multiple URLs).
- Must record a `license_note` per asset — retrieval is not allowed to produce an asset with no
  licensing provenance, even a provisional one.
- Must not violate a site's published access terms (robots.txt / ToS) to obtain an asset.

## §2 Understanding

- Given a `RawMapAsset`, produces a `MapAnnotation`: a `legend: list[LegendEntry]` (symbol →
  meaning) and `pois: list[POICandidate]`, each with `pixel_xy`, `label_text`,
  `label_translation`, `icon_class`, `confidence`, `review_status`.
- `pixel_xy` follows §0: full-resolution asset pixels, regardless of what crop/zoom/downscale
  the model actually saw.
- `confidence` must not be the model's own self-reported score taken at face value — it must be
  derived from a cross-check (e.g. legend-symbol consistency, agreement across repeated passes).
- Any `POICandidate` below the confidence threshold must be routed to `review_status =
  needs_review`, never silently dropped or silently accepted.
- Output must validate against the `MapAnnotation` schema — no stage downstream may consume
  free-text LLM output directly.

## §3 Georeference

- Given a `MapAnnotation` plus its source asset, produces a `GeoreferencedMap`:
  `control_points: list[ControlPoint]` (`old_pixel_xy`, `modern_lonlat`, `source`,
  `from_poi_id` — set when the control point was derived from a §2 POI), `transform_kind`,
  `holdout_error_m_per_point`, `pois_modern: list[WarpedPOI]` (`poi_id`, `lonlat`,
  `uncertainty_radius_m`).
- The transform must preserve *relative* position locally (a point halfway between two old-map
  landmarks must land halfway between their modern equivalents) rather than assume the old map
  is globally accurate — rubber-sheeting/control-point warping, not a single rigid transform.
- Every `GeoreferencedMap` must carry its own QA, measured as **leave-one-out** error per
  control point (fit without that point, measure how far its predicted position lands from its
  true one). Fit residuals don't count: an exact-interpolating transform such as thin-plate
  spline passes through every control point by construction, so its fit residual is always ~0
  and tells you nothing.
- A map with too few control points, or with too-high holdout error, must be flagged
  low-confidence, never silently warped and passed on as if reliable.

## §4 Diff

- Given a `GeoreferencedMap` and a modern reference POI layer, produces a `MapDiff`: per
  warped POI, a `status` (`matched` / `missing_in_modern` / `new_in_modern` /
  `control_point`) and a `highlight_priority`.
- A POI that was used as a control point in §3 gets `status = control_point` and is excluded
  from matched/missing classification — it was forced to align with a modern feature, so
  "matching" it proves nothing.
- Comparison is category-aligned: a `POICandidate.icon_class` is compared only against modern
  POIs of the corresponding category (via an explicit mapping, e.g. "ruin" → OSM
  `historic=ruins`). `new_in_modern` is only reported within mapped categories — otherwise every
  modern shop and bus stop would be flagged as "new".
- Matching must respect each POI's `uncertainty_radius_m` from §3 — a nearest-neighbor match
  outside that radius is not a match.
- A `missing_in_modern` POI must be visually distinguishable at higher priority than a terrain
  change — terrain-change signals are secondary and must not compete visually with missing POIs.
- Output must be valid GeoJSON, directly loadable in QGIS or a plain web map, with no
  project-specific viewer required to interpret it.

## §5 Orchestrator / stage boundaries

- Stages communicate only through the on-disk, schema-validated artifacts in §1–§4 — never
  through shared in-memory state or direct imports of one stage's internals by another.
- Each stage must be independently re-runnable given only its declared input artifact(s).
- A stage's output is reused (skipped) only if both its input artifacts' content hashes **and**
  its own `stage_version` (§0) are unchanged. A prompt, model, or code change must invalidate
  cached output even when the inputs are identical.
- Any stage may be invoked standalone for testing/debugging without the orchestrator.

## §6 Cross-cutting

- **Logging**: milestones only at INFO (one line per meaningful unit of work, e.g. per asset/
  per map), WARNING/ERROR for anything needing human attention, nothing per-item inside a tight
  loop at INFO or above.
- **Testing**: every function/class has unit tests; every stage has at least one acceptance
  test against a checked-in fixture with a known expected output. The automated test suite
  never touches the network or a paid API — HTTP and LLM responses are replayed from recorded
  fixtures. Live-LLM quality evaluation is a separate, manually run harness, not part of CI.
- **Config/secrets**: all external config (API keys, paths) is validated at the boundary
  (`pydantic-settings`), never hardcoded, never committed.
- **Error handling**: broad exception catching only at a boundary (the CLI entrypoint), always
  logged; domain code (each stage's core logic) lets exceptions propagate.
