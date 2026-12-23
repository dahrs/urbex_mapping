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
(`crontab -l`, line tagged `# urbex nightly understand`), it runs stage 2 until 07:00 then stage 3,
logs to `logs/nightly_understand_<date>.out`, skips the night if the external drive isn't mounted,
and removes its own cron line once every sheet is annotated and placed.

One `data/processed/understanding/<image hash>.json` per image: page kind, inferred legend, and POIs
with pixel position, what is there (type such as temple / factory / river / mountain, plus a
short description), label as printed, translation, confidence and review status. A `?` in a label
stands for one printed character that could not be read reliably (`??天皇陵`). Model replies are
cached in `data/processed/understanding/llm_cache/`, so re-runs only pay for what changed.

Each name is read twice (two offset crop grids), then a judge re-checks every tile: it picks the
draft reading that matches the print, or rejects them and marks the doubtful characters as `?`;
Sonnet breaks split votes. Turn it off with `URBEX_UNDERSTANDING_JUDGE=false`; the tie-breaker
model is `URBEX_LLM_TIE_BREAKER_MODEL` (default `sonnet`).

## Placing maps on today's map (stage 3)

```bash
uv run urbex georef run --source stanford                       # prior: URBEX_GEOREF_PRIOR_BBOX (Kyoto–Osaka–Nara)
uv run urbex georef run --prior 135.70,34.90,135.90,35.05       # another area the maps lie in
```

Each accepted name with 2+ legible characters is looked up among today's OpenStreetMap places
inside the prior box; only names found once seed the fit, and RANSAC keeps the places that agree
geometrically. Result per image: `data/processed/georeference/<image hash>.json` with the affine
pixel → lon/lat transform, the control points with their leave-one-out error, every POI's lon/lat
with an uncertainty radius, and a quality flag (`ok`, `low_confidence` below 6 anchors or above
300 m leave-one-out p90, `failed`, `unverified` for tile sources already aligned). A sheet already
placed is skipped unless its annotation or the code/data changed; a different `--prior` alone does
not count, so delete its result to refit it.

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
