# urbex_mapping
Experiments on finding and mapping ruins and urban exploration poi

- [docs/SPEC.md](docs/SPEC.md) — what each pipeline stage must do (requirements/contracts)
- [docs/ROADMAP.md](docs/ROADMAP.md) — tooling choices, sequencing, open decisions
- [CLAUDE.md](CLAUDE.md) — coding standards (typing, errors, logging, tests)

Layout (full tree: ROADMAP §2) — split per stage everywhere:

```
src/urbex_mapping/  cli/ (entrypoint, one module per stage) · common/ · contracts/ (inter-stage models)
                    retrieval/ (stage 1) · understanding/, georeference/, diff/ (stages 2–4, as built)
data/               fixtures/<stage>/ (test recordings) · raw/ (stage 1 output) · processed/<stage>/
tests/              unit/ (mirrors src/) · acceptance/ (one per stage)
spikes/             throwaway experiments (roadmap §7)
docs/               SPEC.md · ROADMAP.md
```

Status: stage 1 (retrieval) works for the Kyoto pilot — pre-1937 Japanese army survey maps from
the National Diet Library, 今昔マップ on the web and Stanford Libraries. Stage 2 (POI extraction) and
stage 3 (georeferencing a sheet from its own names) built; one full Stanford sheet run end to end
(68 m median error). Stage 4 (diff) previewed in `spikes/08_lost_candidates/`, not built.

## Setup

Requires [`uv`](https://docs.astral.sh/uv/) and Python 3.13.

```bash
uv sync                       # installs exactly what uv.lock pins
uv run pre-commit install     # ruff, mypy, pytest + file hygiene on every commit
cp .env.example .env          # optional — every setting has a default
uv run urbex --help
```

Logs go to `logs/urbex_mapping.log` (WARNING and above also print to the terminal).

## Downloading maps (stage 1)

```bash
uv run urbex retrieve ndl                                   # all internet-public NDL sheets (full sheets, with legends)
uv run urbex retrieve konjaku --dataset keihansin \
    --bbox 135.70,34.93,135.82,35.07 --dry-run              # how many tiles/hours a region would take
uv run urbex retrieve konjaku --dataset keihansin --bbox 135.70,34.93,135.82,35.07
uv run urbex retrieve stanford --bbox 135.60,34.80,136.00,35.15 --dry-run  # which scanned sheets cover it
uv run urbex retrieve stanford --bbox 135.60,34.80,136.00,35.15
```

Images land in `data/raw/images/`, described one per line in `data/raw/manifest.jsonl`; Konjaku's
raw tiles are cached in `data/raw/cache/konjaku/`. Re-running a command only downloads what's
missing, including for overlapping regions. Only maps edited in 1936 or earlier are fetched (see
`docs/ROADMAP.md` §6.1 for why). Anything shown from 今昔マップ must display 「今昔マップ on the web」.

Stanford's catalogue dates only the whole series, so each Stanford sheet is dated from the note
printed in its margin (大正十一年測圖昭和二年修正測圖…): one model call per sheet (the `claude` CLI, see
stage 2; model `URBEX_STANFORD_DATING_MODEL`), cached in `data/raw/cache/stanford/dates/`. A sheet
whose date can't be read is skipped. Images are fetched at `URBEX_STANFORD_WIDTH_PX` (default 7320,
half the scan, ~9 MB each).

## Finding POIs on the maps (stage 2)

Needs the [`claude` CLI](https://docs.claude.com/en/docs/claude-code) logged in (`claude login`).
Calls run on your Claude subscription — no API key or per-token bill, but they use your usage quota
(Opus at medium effort ≈ 25 s per 1024 px crop; with the judge, about twice the calls of the two
reading passes alone).

```bash
uv run urbex understand run --source ndl --dry-run         # how many LLM calls it would take
uv run urbex understand run --source-ref ndl:1118645:6      # one page
uv run urbex understand run --source ndl                    # everything from NDL; re-runs skip done pages
uv run urbex understand run --source stanford --until 07:00 # overnight: no call after 07:00, resumes next run
```

A full Stanford sheet at half size takes ~210 calls (~2 h of model time), and a Claude session
limit is reached after roughly 80–130 calls, so plan whole sheets as overnight runs. A run waits
out usage limits by itself (hourly retries); `--until` stops it cleanly, and the next run replays
everything already answered from the cache.

`scripts/nightly_understand.sh` does this unattended for the Stanford sheets: cron runs it at 19:30
(`crontab -l`, line tagged `# urbex nightly understand`), it runs stage 2 until 07:00 then stages 3
and 4, logs to `logs/nightly_understand_<date>.out`, skips the night if the external drive isn't mounted,
and removes its own cron line once every sheet is annotated and placed.

One `data/processed/understanding/<image hash>.json` per image: page kind, inferred legend, and POIs
with pixel position, what is there (type such as temple / factory / river / mountain, plus a
short description), label as printed, translation, confidence and review status. A `?` in a label
stands for one printed character that could not be read reliably (`??天皇陵`). Model replies are
cached in `data/processed/understanding/llm_cache/` (`common/llm_cache.py`), so re-runs only pay for what changed.

Each name is read twice (two offset crop grids), then a judge re-checks every tile: it picks the
draft reading that matches the print, or rejects them and marks the doubtful characters as `?`;
Sonnet breaks split votes. Turn it off with `URBEX_UNDERSTANDING_JUDGE=false`; the tie-breaker
model is `URBEX_LLM_TIE_BREAKER_MODEL` (default `sonnet`). A place only one pass found gets one more
look (the spot circled, one call per tile); if the model sees a symbol or name there, it counts as
found by both. Turn it off with `URBEX_UNDERSTANDING_RECHECK=false`.

## Placing maps on today's map (stage 3)

```bash
uv run urbex georef run --source stanford                       # each sheet searched in its own catalogue frame
uv run urbex georef run --prior 135.70,34.90,135.90,35.05       # the area, for maps without one
```

Each accepted name with 2+ legible characters is looked up among today's OpenStreetMap places
inside the sheet's catalogue frame (Stanford's index gives each sheet's corners) or, without one, the
prior box (`URBEX_GEOREF_PRIOR_BBOX`); only names found once seed the fit, and RANSAC keeps the places that agree
geometrically. Result per image: `data/processed/georeference/<image hash>.json` with the affine
pixel → lon/lat transform, the control points with their leave-one-out error, every POI's lon/lat
with an uncertainty radius, and a quality flag (`ok`, `low_confidence` below 6 anchors or above
300 m leave-one-out p90, `failed`, `unverified` for tile sources already aligned). A sheet already
placed is skipped unless its annotation or the code/data changed; a different `--prior` alone does
not count, so delete its result to refit it.

With catalogue corners, the sheet's printed frame is looked for in the image near where the names fit puts
the corners. Found, the sheet is fitted from it instead (`transform_kind: frame`): the four corners fix its
scale, rotation and shape, the names only its position (features lie ~40 m south of the frame alone). Its
names' leave-one-out error is the QA: `low_confidence` below 4 names, above 300 m p90, or with the names more
than 150 m off the frame; every place gets the same radius (1.6 × that p90). On the Kyoto pilot this placed
places closer to their known features (median 65 m against 85 m) and turned 京都近傍 4 from `low_confidence`
to `ok`. Frame not found, the names fit stands: `frame_check` then gives its median and worst error against
the frame where measured, above 300 m median is `low_confidence`, and no radius is below the error there.

Today's OpenStreetMap comes from a Geofabrik extract read offline (`common/osm_extract.py`, pyosmium):
the public Overpass servers were at capacity or down for days. One manual download per region, into
`data/osm/` (a symlink to the external drive), checked against its `.md5`:

```bash
d=data/osm; f=kansai-261221.osm.pbf   # Geofabrik's dated name; set URBEX_OSM_EXTRACT to a newer one
curl -L -o $d/$f https://download.geofabrik.de/asia/japan/kansai/$f
curl -L -o $d/$f.md5 https://download.geofabrik.de/asia/japan/kansai/$f.md5 && (cd $d && md5sum -c $f.md5)
```

The first stage 3 run indexes it once (~7 min, ~1.3 GB RAM for Kansai's 358 MB) into
`<extract>.<hash>.features.json` beside it. A new extract file name re-runs every fit.
`URBEX_OSM_EXTRACT=""` asks overpass-api.de live instead, within its usage policy (its robots.txt
rule read as aimed at crawlers), with answers cached in `data/processed/georeference/osm_cache/`.

## Finding what is gone (stage 4)

```bash
uv run urbex diff run --source stanford
xdg-open data/processed/diff/index.html      # or copy it anywhere: the page is self-contained
```

Every placed place is compared with today's OpenStreetMap: `control_point` (used to place the sheet),
`matched` (same name within twice its radius, a surveyed point of the same printed height within its radius
for a mountain, or the same kind of place within its radius),
`missing_in_modern` (nothing of its kind within its radius) with a priority — 1 buildings and sites,
2 transport, 3 terrain, where most "losses" are places OSM never mapped — or `unclear` (nothing to
compare, outside the map frame, or a sheet whose fit isn't `ok`, which gets no missing claims).
Today's map is OSM plus GSI's current map (国土地理院 vector tiles, `common/gsi.py`): its temple, shrine,
school, post office, police, hospital and office symbols, its temple, shrine, mountain and pass names, and its
triangulation points and spot heights, which cover the countryside OSM misses (spike 11). A place either source has nearby is not missing. GSI tiles are fetched once per sheet
(~550 tiles, ~25 MB, ~10 min at one request a second) into `data/processed/diff/gsi_cache/`; turn it off with
`URBEX_DIFF_GSI=false`. Unconfirmed detections (seen by one reading pass) stay in, marked as such.
A missing place where OSM is sparse (fewer than 30 mapped places of any compared kind within 1 km — typical of
rural sheets) is flagged `likely_osm_gap`: GSI had nothing there either, but OSM's silence says little. The
review page lists those last and can hide them. A building or site matched only by kind far out in its radius
(beyond half of it: about 1 in 3 such matches is chance) is a `weak_match`, listed after the missing places as
possibly lost.

Before a building or site is listed (missing, or a `weak_match`), its spot on the old sheet is checked
(`diff/symbol_check.py`, spike 14): a name ending in its kind (〜神社, 〜寺 ...) passes; otherwise a model shown
the spot circled beside lettered legend examples (`diff/prompts/`), and not told what stage 2 read, names the
symbols it sees. Stage 2's kind there: `confirmed`; another kind: `reclassified` and compared again as that kind;
nothing: `not_seen`, hidden on the review page unless "show places not confirmed on the old sheet" is ticked.
One call per place (~190 for 10 sheets), cached in `data/processed/diff/llm_cache/`; turn it off with
`URBEX_DIFF_SYMBOL_CHECK=false`.

Per image: `data/processed/diff/<image hash>.json` and `.geojson` (also every modern feature of a
compared kind that nothing old matched, `new_in_modern`); for all sheets: `all.geojson` (for QGIS) and
`index.html`, a review page (Leaflet + OpenStreetMap tiles) listing the missing places with a crop of
the old sheet and links to OpenStreetMap, the GSI map and Google Maps. A sheet is redone when its fit or the code changed.

## Environment on the Raspberry Pi (external drive)

The SD card is small, so everything that takes real space is a symlink to
`/media/dahrs/My_passport` — **the drive must be mounted** or `uv run`, the checks, and anything
touching map data fail:

| Path | Actual location |
|---|---|
| `.venv` | `/media/dahrs/My_passport/urbex_mapping-venv` |
| `data/raw` | `/media/dahrs/My_passport/urbex_mapping-data/raw` |
| `data/processed` | `/media/dahrs/My_passport/urbex_mapping-data/processed` |
| `data/osm` | `/media/dahrs/My_passport/urbex_mapping-data/osm` |
| `logs` | `/media/dahrs/My_passport/urbex_mapping-data/logs` |
| `.cache` (mypy/ruff/pytest caches, see `pyproject.toml`) | `/media/dahrs/My_passport/urbex_mapping-cache` |
| `~/.cache/pre-commit` (machine-wide) | `/media/dahrs/My_passport/pre-commit-cache` |

The `uv` package cache is also there (machine-wide `UV_CACHE_DIR` in `~/.bashrc`). Test runs use
pytest's temp dirs under `/tmp`, which is RAM (tmpfs) on this Pi, not the SD card. On a fresh
clone elsewhere, skip the symlinks: `uv sync` creates a normal `.venv`, and `data/`, `logs/` and
`.cache/` are created on first use.

To check the review page headlessly on the Pi, Playwright and its Chromium sit in `.cache/` too, outside the
project's dependencies (not in `pyproject.toml`; ~460 MB): `.cache/playwright-venv` and `.cache/ms-playwright`.
Run a script with `PLAYWRIGHT_BROWSERS_PATH=.cache/ms-playwright .cache/playwright-venv/bin/python <script>`.
To set it up again: `uv venv .cache/playwright-venv && uv pip install --python .cache/playwright-venv/bin/python
playwright`, then `PLAYWRIGHT_BROWSERS_PATH=.cache/ms-playwright .cache/playwright-venv/bin/playwright install
chromium-headless-shell`.
