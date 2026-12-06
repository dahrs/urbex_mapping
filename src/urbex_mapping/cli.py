"""`urbex` command-line entrypoint — the project's only boundary layer (spec §6).

`main()` is the one place allowed to catch broad exceptions: it logs the full traceback to the
log file, then exits non-zero.
"""

from __future__ import annotations

import logging
import sys
from typing import Annotated

import typer
from pydantic import ValidationError

from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.http import build_fetcher
from urbex_mapping.common.logging import LOG_FILE_NAME, configure_logging
from urbex_mapping.retrieval.base import RetrievalReport, retrieve
from urbex_mapping.retrieval.sites.konjaku import BLOCK_TILES, KonjakuSource
from urbex_mapping.retrieval.sites.ndl import NdlSource
from urbex_mapping.retrieval.storage import AssetStore

log = logging.getLogger(__name__)

# Tracebacks go to the log file via main(); typer's own pretty-printer would swallow them.
app = typer.Typer(no_args_is_help=True, pretty_exceptions_enable=False, add_completion=False)
retrieve_app = typer.Typer(no_args_is_help=True, help="Stage 1: download historical maps into data/raw (spec §1).")
app.add_typer(retrieve_app, name="retrieve")

LimitOption = Annotated[int | None, typer.Option(min=1, help="Max images to download this run.")]


@app.callback()
def _root() -> None:
    """Find undocumented ruins and lost POIs by aligning historical maps with modern ones."""


@app.command()
def show_config() -> None:
    """Print the resolved settings (env vars + .env + defaults)."""
    for field, value in get_settings().model_dump().items():
        typer.echo(f"{field} = {value}")


@retrieve_app.command("ndl")
def retrieve_ndl(limit: LimitOption = None) -> None:
    """Internet-public army survey maps from the National Diet Library (full sheets, with legends)."""
    settings = get_settings()
    source = NdlSource(build_fetcher(settings), max_edition_year=settings.max_edition_year)
    _echo_report(retrieve(source, AssetStore(settings.raw_dir), limit=limit))


@retrieve_app.command("konjaku")
def retrieve_konjaku(
    bbox: Annotated[
        BBox | None, typer.Option(parser=BBox.parse, help="west,south,east,north in WGS84. Default: all of Japan.")
    ] = None,
    dataset: Annotated[
        list[str] | None, typer.Option(help="Dataset folder, e.g. keihansin. Repeatable. Default: all.")
    ] = None,
    limit: LimitOption = None,
    dry_run: Annotated[bool, typer.Option(help="Only discover coverage and estimate the download.")] = False,
) -> None:
    """Pre-aligned army survey map tiles from 今昔マップ on the web, mosaicked into 16x16-tile blocks."""
    settings = get_settings()
    source = KonjakuSource(
        build_fetcher(settings),
        settings.raw_dir / "konjaku_tiles",
        max_edition_year=settings.max_edition_year,
        datasets=set(dataset) if dataset else None,
    )
    try:
        source.eras()
    except ValueError as err:
        raise typer.BadParameter(str(err), param_hint="--dataset") from err

    if dry_run:
        blocks = sum(1 for _ in source.discover(bbox))
        requests = blocks * BLOCK_TILES**2
        hours = requests * settings.http_min_interval_s / 3600
        typer.echo(f"{blocks} block(s); up to {requests} tile requests, ~{hours:.1f} h at the configured rate")
        return
    _echo_report(retrieve(source, AssetStore(settings.raw_dir), region=bbox, limit=limit))


def _echo_report(report: RetrievalReport) -> None:
    typer.echo(
        f"{report.source}: {report.stored} new, {report.already_known} already stored, "
        f"{report.duplicates} duplicate, {report.empty} empty ({report.discovered} discovered)"
    )


def main() -> None:
    try:
        settings = get_settings()
    except ValidationError as exc:
        # Logging can't be set up without valid settings, so stderr is the only channel here.
        typer.echo(f"Invalid configuration (URBEX_* env vars / .env):\n{exc}", err=True)
        sys.exit(2)

    configure_logging(settings)
    try:
        app()
    except Exception:
        log.exception("unhandled error, aborting")
        typer.echo(f"Full traceback in {settings.log_dir / LOG_FILE_NAME}", err=True)
        sys.exit(1)
