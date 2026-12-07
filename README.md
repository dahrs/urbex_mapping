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
the National Diet Library and 今昔マップ on the web. Stages 2–4 not started.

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
```

Images land in `data/raw/images/`, described one per line in `data/raw/manifest.jsonl`; Konjaku's
raw tiles are cached in `data/raw/cache/konjaku/`. Re-running a command only downloads what's
missing, including for overlapping regions. Only maps edited in 1936 or earlier are fetched (see
`docs/ROADMAP.md` §6.1 for why). Anything shown from 今昔マップ must display 「今昔マップ on the web」.

## Environment on the Raspberry Pi (external drive)

The SD card is small, so everything that takes real space is a symlink to
`/media/dahrs/My_passport` — **the drive must be mounted** or `uv run`, the checks, and anything
touching map data fail:

| Path | Actual location |
|---|---|
| `.venv` | `/media/dahrs/My_passport/urbex_mapping-venv` |
| `data/raw` | `/media/dahrs/My_passport/urbex_mapping-data/raw` |
| `data/processed` | `/media/dahrs/My_passport/urbex_mapping-data/processed` |
| `logs` | `/media/dahrs/My_passport/urbex_mapping-data/logs` |
| `.cache` (mypy/ruff/pytest caches, see `pyproject.toml`) | `/media/dahrs/My_passport/urbex_mapping-cache` |
| `~/.cache/pre-commit` (machine-wide) | `/media/dahrs/My_passport/pre-commit-cache` |

The `uv` package cache is also there (machine-wide `UV_CACHE_DIR` in `~/.bashrc`). Test runs use
pytest's temp dirs under `/tmp`, which is RAM (tmpfs) on this Pi, not the SD card. On a fresh
clone elsewhere, skip the symlinks: `uv sync` creates a normal `.venv`, and `data/`, `logs/` and
`.cache/` are created on first use.
