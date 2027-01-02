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
- A `RawMapAsset` is immutable once written: `source` (adapter name), `source_ref` (stable id of
  this image within its source — what resume/skip logic keys on), `source_item_id` (the catalog
  item it belongs to), `page_index` (null if not paged), `title`, `edition_year`, `source_url`
  (the exact URL fetched, or the tile root for mosaics), `license_note`, `georeference` (see
  below), `local_path` (relative to the raw-data dir), `content_hash`, `mime_type`, `width`,
  `height`, `retrieved_at`, `stage_version` (§0).
- One `RawMapAsset` = one raster image. A multi-page item (a PDF atlas, a map sheet photographed
  in sections) yields one asset per page, all sharing `source_item_id`.
- A source that serves imagery already aligned to the modern world (e.g. web-map tiles) records
  that in `georeference`: the image's bounds as `(west, south, east, north)` in WGS84 plus the CRS
  of its pixel grid (e.g. `EPSG:3857`). Null when the source provides no alignment.
- A source whose catalogue says where a sheet's printed frame lies (e.g. Stanford's index map: the frame
  corners) records it as `catalogue_extent`: the bounds plus their datum (`wgs84`, `tokyo`). It is not an
  alignment — which pixels the corners are is unknown — so stage 3 still fits the sheet (amended 2026-12-22).
- **Edition cutoff**: only maps whose `edition_year` (latest possible year of the content) is
  known and ≤ the configured maximum (default 1936) are retrieved. Japanese army survey maps were
  deliberately falsified from ~1937 (ROADMAP §6.1); an unknown year is skipped, not guessed. When
  the catalogue dates only a whole series, the year comes from the sheet's printed date note (the
  model transcribes it, code turns era dates into years, the latest one counts) (amended 2026-12-17).
- Re-running retrieval never re-downloads an image whose `source_ref` is already stored.
- Must deduplicate by content hash, not by URL (the same map image can appear at multiple URLs).
- Must record a `license_note` per asset — retrieval is not allowed to produce an asset with no
  licensing provenance, even a provisional one.
- Must not violate a site's published access terms (robots.txt / ToS) to obtain an asset.

## §2 Understanding

- Given a `RawMapAsset`, produces a `MapAnnotation`: the asset's `page_kind` (`map`, `cover`,
  `duplicate_exposure`, `other` — only `map` pages get POIs; a source may photograph one sheet as
  several pages plus covers and re-exposures), a `legend: list[LegendEntry]` (symbol → meaning,
  marked as read from the sheet or inferred from the era's standard symbol set when the sheet has
  none) and `pois: list[POICandidate]`, each with `poi_id`, `pixel_xy`, `label_text`,
  `label_translation`, `known_as`, `icon_class`, `symbol`, `confidence`, `review_status`.
- Every POI says *what* is there, not just where: `icon_class` from a closed list covering
  buildings and institutions, historic and burial sites, transport, and named natural/land features
  (river, pond, beach, cape, mountain, pass, cave, park, forest, ...), each mapped to a coarse
  `IconGroup` (`contracts.map_annotation.ICON_GROUPS`); plus a free-text `description` of what is
  drawn, for anything the list can't express (amended 2026-12-07). Administrative area names
  (districts, villages), railway/road line names and 至〜 ("to …") destination markers are not
  POIs (amended 2026-12-08).
- A second printed caption for the same place (another language or script — e.g. English on
  bilingual sheets) goes in `secondary_label`, on the same POI, never as a POI of its own
  (amended 2026-12-08).
- The system prompt tells the model which sheet it reads (catalogue title, edition year, and lon/lat bounds when the
  source provides them) and to expect map vocabulary and proper names of that area (amended
  2026-12-08).
- Labels may be in any language and script; prompt examples cover several (amended 2026-12-08).
- `label_text` is in reading order (horizontal CJK on sheets before 1946 reads right-to-left). The
  model reverses such text inconsistently, and reporting character positions didn't help (they
  matched what it wrote, not the print); code reverses a CJK label that starts with a name-final
  character (址, 陵, 驛, 校, ...) and doesn't end with one (amended 2026-12-08).
- `label_text` is the text exactly as printed; anything the model knows rather than reads (an
  official or modern name) goes in `known_as`, never into `label_text` (amended 2026-12-07: the
  model replaced printed names with official ones in spike §7.1).
- `pixel_xy` follows §0: full-resolution asset pixels, regardless of what crop/zoom/downscale
  the model actually saw.
- `confidence` must not be the model's own self-reported score taken at face value — it must be
  derived from a cross-check (e.g. legend-symbol consistency, agreement across repeated passes).
  Currently: the share of independent passes (each over a differently-offset crop grid) that
  detected the POI. A place some pass missed gets one more look at that spot (circled, the readers'
  labels not shown); "present" counts as one more pass finding it (amended 2026-12-22, spike 10).
  Passes that found the same place but disagree on its `IconGroup` also send it to review; "other"
  is no opinion and disagrees with nothing (amended 2026-12-17, spike 09).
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
  low-confidence, never silently warped and passed on as if reliable. `quality` is `ok`,
  `low_confidence`, `unverified` (source alignment adopted, unchecked) or `failed` (no fit); stage 4
  claims nothing missing from anything but `ok` (amended 2026-12-17).
- A control point from a §2 name is only proposed by the name; it is accepted when it agrees
  geometrically with the others (RANSAC), and names that repeat in the search area never seed the
  fit (amended 2026-12-17, spike 07).
- With a `catalogue_extent` (§1), anchors are searched for only in that frame (plus a margin), and the
  printed frame is looked for in the image where the names fit puts its corners (amended 2026-12-22).
- When the printed frame is found, the map is fitted from it (amended 2026-12-26): the four corners
  (`source = frame_corner`) fix scale, rotation and shape; the §2 names only its position, by their median
  offset. The names become the check: their leave-one-out error, as the error of the position the others
  give, sets the radius and the gates (too few names, too high an error, or names too far off the frame →
  `low_confidence`). Such a map is judged by these gates, not the names fit's, so a sheet the names alone
  placed badly can be `ok`.
- When it is not found, the names fit stands, measured against the frame where it was (`frame_check`): a
  median error over the leave-one-out gate flags the map `low_confidence`, and no POI's radius is smaller
  than the error measured at its pixel.
- If the `RawMapAsset` carries a source `georeference` (§1), stage 3 may adopt it
  (`transform_kind = source_provided`) instead of fitting control points. With no control points
  there's no holdout error, so such a map is marked `unverified` unless it has been checked
  against an independent reference (e.g. control points from §2 POIs with known modern positions).

## §4 Diff

- Given a `GeoreferencedMap` and a modern reference POI layer, produces a `MapDiff`: per
  warped POI, a `status` (`matched` / `missing_in_modern` / `new_in_modern` /
  `control_point` / `unclear`) and a `highlight_priority`. `unclear`: nothing to compare (no modern
  category for its class, neither label nor symbol), a place outside the map frame (legend, margin
  notes), or a missing claim withheld because the map's fit is not `ok` (amended 2026-12-22).
- A POI that was used as a control point in §3 gets `status = control_point` and is excluded
  from matched/missing classification — it was forced to align with a modern feature, so
  "matching" it proves nothing.
- Comparison is category-aligned: a `POICandidate.icon_class` is compared only against modern
  POIs of the corresponding category (via an explicit mapping, e.g. "ruin" → OSM
  `historic=ruins`). `new_in_modern` is only reported within mapped categories — otherwise every
  modern shop and bus stop would be flagged as "new".
- Matching must respect each POI's `uncertainty_radius_m` from §3 — a nearest-neighbor match
  outside that radius is not a match.
- A `missing_in_modern` POI where the modern layer is sparse around it is flagged `likely_osm_gap`
  (amended 2026-12-23): in rural areas an absence from OSM is weak evidence of a loss.
- The modern layer may combine sources (amended 2026-12-25): OSM, plus GSI's current-map symbols and
  temple/shrine names (国土地理院 vector tiles, attribution required). A POI matched by any source is not
  missing; `new_in_modern` comes from OSM only, so a feature both sources map is not reported twice.
- A mountain or pass with a printed height may match a surveyed point (GSI's triangulation points, benchmarks
  and spot heights) of the same height, ±5 m, within its radius capped at 600 m (amended 2026-12-26): a
  height agreeing that closely is strong evidence, chance about 1 in 300 at an `ok` fit's radius. A surveyed
  point never matches by kind alone.
- On an `ok` fit, a building or site (priority 1) matched only by kind beyond half its radius is flagged
  `weak_match` (amended 2026-12-26): it stays `matched`, but about 1 in 3 such matches is chance, so the
  review page lists it after the missing places as possibly lost.
- A place the review page would list (a priority-1 `missing_in_modern` or a `weak_match`) of a kind with a legend
  symbol (shrine, temple, school, office, post office, hospital, factory, cemetery or tomb, police) is checked on
  the old sheet first (amended 2027-01-01, spike 14): a name ending in its kind (〜神社, 〜寺, 〜學校 ...) passes
  as `named`; otherwise a model, not told stage 2's kind, lists the legend symbols it sees in a ring around the
  spot. Its kind among them: `confirmed`. Another checked kind only: `reclassified`, compared again as that kind
  (stage 2's kind kept as `read_as`). None: `not_seen`, kept in the output but hidden from the review page by default.
  Stage 2 invents common symbols (70 % of a reviewed missing sample was misread); the check dropped 25 of 26
  misreads and kept 10–11 of 12 real places.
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
