# urbex_mapping coding standards

Source of truth for *how* code here is written. Enforced, not advisory: `ruff`, `mypy --strict`
and `pytest` run in pre-commit and in CI (`.github/workflows/lint-and-test.yml`); a change that
fails any of them doesn't merge.

The other two docs, and what goes where:
- [`docs/SPEC.md`](docs/SPEC.md) — *what* each stage must do: contracts, invariants. Cited as
  "spec §n" in code and docs. If code and spec disagree, either the code is a bug or the spec
  needs a deliberate amendment — never a silent drift.
- [`docs/ROADMAP.md`](docs/ROADMAP.md) — *which tools, in what order*, research/experiment
  spots, paid-vs-free decisions, open questions.

## Running the checks

```bash
uv sync                              # install exactly what uv.lock pins
uv run ruff check --fix && uv run ruff format
uv run mypy                          # src/ and tests/, strict (see [tool.mypy])
uv run pytest -q
uv run pre-commit install            # once per clone; hooks then run on every commit
uv run pre-commit run --all-files    # everything CI runs, plus file-hygiene hooks
```

## Environment & dependencies

- Python 3.13 (`.python-version`); every dependency is declared in `pyproject.toml` and pinned
  exactly in `uv.lock`, which is committed. Add/remove with `uv add` / `uv remove` (never a bare
  `pip install`), so the lockfile can't drift from what's actually installed.
- This runs on a Raspberry Pi (aarch64, no GPU, small and nearly full SD card). Before adding a
  dependency: confirm it ships an aarch64 wheel for this Python version, and check its installed
  size. Anything large (ML frameworks, browser binaries) needs an explicit decision first.
- **Nothing that takes real space goes on the SD card.** Venv, data, logs, and caches are already
  symlinked to the external drive (README, "Environment on the Raspberry Pi"). Any new
  space-consuming path (a model cache, a downloads dir, a DB file) gets the same treatment before
  first use — tool caches go under `.cache/`, output under `data/`.
- Native libraries count as dependencies too. GDAL comes bundled inside the `rasterio` wheel —
  don't add a system-installed GDAL alongside it.
- Never call real network services or paid APIs from tests (spec §6) — replay recorded fixtures.

## Typing

Every function/method signature and every class attribute is typed; `mypy --strict` enforces it.

- Generics always parametrized: `dict[str, Any]`, `list[RawMapAsset]` — never bare `dict`/`list`.
- `from __future__ import annotations` at the top of every module.
- A function typed to return a concrete type must not return an `Any` expression directly
  (`no-any-return`): assign it to an annotated local first (`json.loads()` is the usual culprit).
- A third-party package without type stubs gets exactly one `ignore_missing_imports` entry in
  `[[tool.mypy.overrides]]`, not per-call-site `# type: ignore`s.

## Pydantic

A `pydantic.BaseModel` for every inter-stage artifact (spec §0–§4) and for settings. Fields get
real types — nest another `BaseModel` rather than accepting an untyped `dict` blob. A purely
internal working structure that's built up and mutated across a few functions before being
finalized can be a plain typed `dict` with a `TypeAlias`; validate it into the real model at the
point it's written to disk.

## Error handling

**Only a boundary catches broad exceptions, and it always logs what it catches.** The boundary
is `urbex_mapping.cli.main()` — it logs the full traceback with `log.exception(...)` and exits
non-zero. Everywhere else, let exceptions propagate: catching broadly inside a stage to "keep
going" hides exactly the bug that should have been fixed.

- A **specific** exception may be caught inside domain code only for a documented, expected
  fallback — and that fallback is still logged (`debug`/`info`), never silent.
- Raise plain builtins (`ValueError`, `FileNotFoundError`, ...) for invalid input/state. Add a
  custom exception class only when a caller genuinely needs to branch on that failure versus
  any other error; there is no project base exception until one is needed.
- Never `except Exception: pass`.

## Logging

Modules use plain `log = logging.getLogger(__name__)` at module scope. Only the boundary
(`cli.main`) calls `common.logging.configure_logging`, after settings validate — so importing a
module never reads config or touches the filesystem. Output: `logs/urbex_mapping.log` (rotating,
gitignored); WARNING+ also echoed to stderr as one line, with the traceback kept to the file.

- **INFO = milestones only**: one line per meaningful unit of work (a site scraped, a map
  annotated), with counts — `retrieval done site=rumsey assets=42 skipped=3`.
- **WARNING** = something a human should look at but the run continued (e.g. a map flagged
  low-confidence). **ERROR** = a unit of work failed.
- Nothing at INFO or above inside a per-item loop — that's what buries real errors. Per-item
  detail goes to DEBUG (`URBEX_LOG_LEVEL=DEBUG`).
- Use `%`-style lazy args (`log.info("x=%s", x)`), not f-strings, in log calls.

## Comments & docs

- Module docstring: one or two lines on what the module is for, citing the spec section it
  implements.
- Comments explain *why* (a constraint, a gotcha, a non-obvious choice) — never *what* the next
  line does. If removing a comment wouldn't confuse a reader, delete it.
- Public functions get a one-line docstring when the name + types don't already say it all.
- A decision that took real investigation (a tool choice, a rejected approach) gets a short ADR
  in `docs/adr/NNNN-title.md`, not a long comment.
- Changing the repo structure, tooling, or setup steps means updating `README.md` in the same
  change.

## Naming

- Functions: `snake_case`, verb-first, clear over short (`warp_points`, `discover_assets`).
  Leading underscore = private to the module.
- Classes: `PascalCase` nouns. Constants: `UPPER_SNAKE_CASE` at module scope.
- Variables and parameters: `snake_case`, enforced by ruff's `N` rules.

## Tests

- `tests/unit/<package>/test_<module>.py` — mirrors `src/urbex_mapping/` one-to-one
  (`retrieval/sites/ndl.py` → `tests/unit/retrieval/sites/test_ndl.py`); one file per module
  under test, never reaching across modules. Each test folder needs an `__init__.py`.
- `tests/acceptance/test_<stage>.py` — a whole stage run against checked-in fixtures in
  `data/fixtures/<stage>/<source>/` with a known expected output (spec §6). Every stage has at
  least one.
- Test names are `test_<function_or_class>_<scenario>`, so a failing name alone says what broke
  (`test_warp_points_preserves_midpoint`, not `test_warp_2`).
- Shared test helpers: fixtures in `tests/conftest.py`, shared fakes (e.g. `FakeFetcher`) and
  fixture-registration helpers in `tests/fakes.py` — no copy-pasted helpers.
- Fixtures under `data/fixtures/` are byte-exact recordings of real responses (excluded from the
  whitespace hooks). Record a new one from the live service once; never hand-write one.

## Avoid duplicate functions

Before writing a helper, check `urbex_mapping.common` and the sibling modules. Logic two stages
need lives in `common/`, imported by both — stages still never import each other (spec §5).

## Project layout

Full tree and rationale: `docs/ROADMAP.md` §2. Everything is split per stage the same way —
package, CLI module, fixtures, processed data, tests. The rules that matter when adding code:

- A model one stage writes and another reads goes in `contracts/` (one module per artifact). A
  stage never imports another stage's package — only `common/` and `contracts/`.
- A stage's CLI commands go in their own `cli/<verb>.py`, registered in `cli/app.py`.
- Stage output goes under `data/processed/<stage>/`; a source's working files under
  `data/raw/cache/<source>/`.
- Experiments go in `spikes/<nn>_<topic>/`, never in `src/`.

Current state: `cli/` (app, retrieve, understand, georef, diff), `common/` (config, logging, geo,
projection, http, claude_cli, llm_cache, cjk, osm, osm_extract, gsi, mvt, japanese_dates), `contracts/` (raw_map_asset,
map_annotation, georeferenced_map, map_diff), `retrieval/` (stage 1: NDL, Konjaku, Stanford),
`understanding/` (stage 2), `georeference/` (stage 3), `diff/` (stage 4).

## LLM prompts

Prompts are files in the stage's `prompts/` folder (`understanding/prompts/*.md`), never string
literals in code. Their hash is part of `stage_version`, so editing one invalidates cached output by
itself — no manual version bump. Every reply is parsed into a pydantic model before use (spec §2).
LLM calls go through `common.claude_cli` (tests inject `tests.fakes.FakeLlm`).
