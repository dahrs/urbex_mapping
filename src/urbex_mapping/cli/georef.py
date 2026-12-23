"""`urbex georef ...` — stage 3 commands (spec §3)."""

from __future__ import annotations

from typing import Annotated

import typer

from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.http import PoliteFetcher
from urbex_mapping.common.osm import Gazetteer, OsmGazetteer
from urbex_mapping.common.osm_extract import OsmExtractGazetteer
from urbex_mapping.contracts.raw_map_asset import read_raw_assets
from urbex_mapping.georeference.georeference import STAGE_NAME, Georeferencer, georeference_assets

georef_app = typer.Typer(no_args_is_help=True, help="Stage 3: place each annotated map on today's map (spec §3).")


@georef_app.command("run")
def georef_run(
    source: Annotated[str | None, typer.Option(help="Only assets from this source, e.g. stanford.")] = None,
    source_ref: Annotated[list[str] | None, typer.Option(help="Only these assets. Repeatable.")] = None,
    prior: Annotated[
        BBox | None,
        typer.Option(
            parser=BBox.parse,
            help="west,south,east,north for maps with no catalogue frame. Default: URBEX_GEOREF_PRIOR_BBOX.",
        ),
    ] = None,
) -> None:
    """Fit each annotated map from its names; already-done maps are skipped unless the annotation or code changed."""
    settings = get_settings()
    assets = [
        a
        for a in read_raw_assets(settings.raw_dir)
        if (source is None or a.source == source) and (not source_ref or a.source_ref in source_ref)
    ]
    if not assets:
        raise typer.BadParameter("no stored asset matches", param_hint="--source / --source-ref")
    out_dir = settings.processed_dir / STAGE_NAME
    gazetteer: Gazetteer
    if settings.osm_extract_path is not None:
        gazetteer = OsmExtractGazetteer(settings.osm_extract_path)
    else:
        # Overpass API: its robots rule targets crawlers, its usage policy is followed instead (common/osm.py).
        fetcher = PoliteFetcher(
            settings.user_agent, settings.http_min_interval_s, settings.osm_timeout_s, obey_robots=False
        )
        gazetteer = OsmGazetteer(fetcher, out_dir / "osm_cache")
    report = georeference_assets(
        assets,
        settings.processed_dir / "understanding",
        out_dir,
        Georeferencer(gazetteer),
        prior or BBox.parse(settings.georef_prior_bbox),
        raw_dir=settings.raw_dir,
    )
    quality = ", ".join(f"{n} {q}" for q, n in sorted(report.quality.items())) or "none"
    typer.echo(
        f"{report.georeferenced} georeferenced ({quality}), {report.skipped} already done, "
        f"{report.no_annotation} not annotated yet"
    )
