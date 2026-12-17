"""`urbex understand ...` — stage 2 commands (spec §2)."""

from __future__ import annotations

from typing import Annotated

import typer

from urbex_mapping.common.claude_cli import ClaudeCli
from urbex_mapping.common.config import get_settings
from urbex_mapping.contracts.raw_map_asset import read_raw_assets
from urbex_mapping.understanding.annotate import STAGE_NAME, Annotator, annotate_assets
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.judge import Judge
from urbex_mapping.understanding.tiling import crop_boxes, pass_offset

understand_app = typer.Typer(no_args_is_help=True, help="Stage 2: find POIs on each map with a vision LLM (spec §2).")


@understand_app.command("run")
def understand_run(
    source: Annotated[str | None, typer.Option(help="Only assets from this source, e.g. ndl.")] = None,
    source_ref: Annotated[list[str] | None, typer.Option(help="Only these assets. Repeatable.")] = None,
    limit: Annotated[int | None, typer.Option(min=1, help="Max assets to annotate this run.")] = None,
    model: Annotated[str | None, typer.Option(help="claude model alias. Default: URBEX_LLM_MODEL.")] = None,
    dry_run: Annotated[bool, typer.Option(help="Only count the LLM calls a full run would make.")] = False,
) -> None:
    """Annotate stored maps; already-annotated ones are skipped unless the prompt/model/code changed."""
    settings = get_settings()
    assets = [
        a
        for a in read_raw_assets(settings.raw_dir)
        if (source is None or a.source == source) and (not source_ref or a.source_ref in source_ref)
    ]
    if not assets:
        raise typer.BadParameter("no stored asset matches", param_hint="--source / --source-ref")

    passes = settings.understanding_passes
    if dry_run:
        crops = sum(
            len(crop_boxes(a.width, a.height, offset_px=pass_offset(p, passes))) for a in assets for p in range(passes)
        )
        paged = sum(a.page_index is not None for a in assets)
        judge_calls = ""
        if settings.understanding_judge:  # 2 votes per tile of the first grid, plus some tie/context calls
            tiles = sum(len(crop_boxes(a.width, a.height)) for a in assets)
            judge_calls = f" + up to {2 * tiles} judge call(s) (more on splits)"
        typer.echo(
            f"{len(assets)} asset(s): up to {crops} crop call(s) + {paged} page-kind call(s){judge_calls}, "
            "minus anything cached or found not to be a map"
        )
        return

    def client(name: str) -> ClaudeCli:
        return ClaudeCli(
            name,
            effort=settings.llm_effort,
            timeout_s=settings.llm_timeout_s,
            usage_limit_wait_s=settings.llm_usage_limit_wait_s,
        )

    llm = client(model or settings.llm_model)
    out_dir = settings.processed_dir / STAGE_NAME
    cache = ResponseCache(out_dir / "llm_cache")
    judge = Judge(llm, client(settings.llm_tie_breaker_model), cache) if settings.understanding_judge else None
    annotator = Annotator(llm, cache, passes=passes, judge=judge)
    report = annotate_assets(assets, settings.raw_dir, out_dir, annotator, limit=limit)
    typer.echo(
        f"{report.annotated} annotated, {report.skipped} already done, {report.non_map} not a map; "
        f"{report.pois} POIs, {report.needs_review} need review"
    )
