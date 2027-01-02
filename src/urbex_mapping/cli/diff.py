"""`urbex diff ...` — stage 4 commands (spec §4)."""

from __future__ import annotations

from typing import Annotated

import typer

from urbex_mapping.common.claude_cli import ClaudeCli
from urbex_mapping.common.config import get_settings
from urbex_mapping.common.gsi import GsiGazetteer
from urbex_mapping.common.http import PoliteFetcher
from urbex_mapping.common.llm_cache import ResponseCache
from urbex_mapping.common.osm import CombinedGazetteer, Gazetteer, OsmGazetteer
from urbex_mapping.common.osm_extract import OsmExtractGazetteer
from urbex_mapping.contracts.raw_map_asset import read_raw_assets
from urbex_mapping.diff.diff import STAGE_NAME, diff_assets
from urbex_mapping.diff.symbol_check import SymbolChecker

diff_app = typer.Typer(no_args_is_help=True, help="Stage 4: compare each placed map with today's map (spec §4).")


@diff_app.command("run")
def diff_run(
    source: Annotated[str | None, typer.Option(help="Only assets from this source, e.g. stanford.")] = None,
    source_ref: Annotated[list[str] | None, typer.Option(help="Only these assets. Repeatable.")] = None,
) -> None:
    """Classify every placed POI against OpenStreetMap (and GSI's map symbols), checking each place it would list
    on the old sheet first (one model call each, cached); writes per-map GeoJSON, all.geojson and index.html."""
    settings = get_settings()
    assets = [
        a
        for a in read_raw_assets(settings.raw_dir)
        if (source is None or a.source == source) and (not source_ref or a.source_ref in source_ref)
    ]
    if not assets:
        raise typer.BadParameter("no stored asset matches", param_hint="--source / --source-ref")
    gazetteer: Gazetteer
    if settings.osm_extract_path is not None:
        gazetteer = OsmExtractGazetteer(settings.osm_extract_path)
    else:
        fetcher = PoliteFetcher(
            settings.user_agent, settings.http_min_interval_s, settings.osm_timeout_s, obey_robots=False
        )
        gazetteer = OsmGazetteer(fetcher, settings.processed_dir / "georeference" / "osm_cache")
    if settings.diff_gsi:
        # No robots.txt on the tile host; tiles are published for map clients, fetched at the usual spacing.
        tiles = PoliteFetcher(
            settings.user_agent, settings.http_min_interval_s, settings.http_timeout_s, obey_robots=False
        )
        gazetteer = CombinedGazetteer(gazetteer, GsiGazetteer(tiles, settings.processed_dir / STAGE_NAME / "gsi_cache"))
    checker = None
    if settings.diff_symbol_check:
        llm = ClaudeCli(
            settings.llm_model,
            effort=settings.llm_effort,
            timeout_s=settings.llm_timeout_s,
            usage_limit_wait_s=settings.llm_usage_limit_wait_s,
        )
        checker = SymbolChecker(llm, ResponseCache(settings.processed_dir / STAGE_NAME / "llm_cache"))
    report = diff_assets(assets, settings.processed_dir, settings.raw_dir, gazetteer, checker)
    counts = ", ".join(f"{n} {s}" for s, n in sorted(report.status.items())) or "nothing new"
    typer.echo(
        f"{report.diffed} diffed ({counts}), {report.skipped} already done, {report.not_ready} not placed yet. "
        f"Review page: {settings.processed_dir / STAGE_NAME / 'index.html'}"
    )
