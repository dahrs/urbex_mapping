# urbex_mapping
Experiments on finding and mapping ruins and urban exploration poi

- [docs/SPEC.md](docs/SPEC.md) — what each pipeline stage must do (requirements/contracts)
- [docs/ROADMAP.md](docs/ROADMAP.md) — tooling choices, sequencing, open decisions
- [CLAUDE.md](CLAUDE.md) — coding standards (typing, errors, logging, tests)

Status: Phase 0 (scaffold) done — config, logging, CLI boundary, checks. No pipeline stage yet.

## Setup

Requires [`uv`](https://docs.astral.sh/uv/) and Python 3.13.

```bash
uv sync                       # installs exactly what uv.lock pins
uv run pre-commit install     # ruff, mypy, pytest + file hygiene on every commit
cp .env.example .env          # optional — every setting has a default
uv run urbex --help
```

Logs go to `logs/urbex_mapping.log` (WARNING and above also print to the terminal).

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
