"""`urbex understand ...` — stage 2 commands (spec §2)."""

from __future__ import annotations

import logging
from datetime import datetime, time, timedelta
from typing import Annotated

import typer

from urbex_mapping.common.claude_cli import ClaudeCli, DeadlineReached
from urbex_mapping.common.config import get_settings
from urbex_mapping.contracts.raw_map_asset import read_raw_assets
from urbex_mapping.understanding.annotate import STAGE_NAME, Annotator, annotate_assets
from urbex_mapping.understanding.extract import ResponseCache
from urbex_mapping.understanding.judge import Judge
from urbex_mapping.understanding.recheck import Rechecker
from urbex_mapping.understanding.tiling import crop_boxes, pass_offset

log = logging.getLogger(__name__)

understand_app = typer.Typer(no_args_is_help=True, help="Stage 2: find POIs on each map with a vision LLM (spec §2).")


@understand_app.command("run")
def understand_run(
    source: Annotated[str | None, typer.Option(help="Only assets from this source, e.g. ndl.")] = None,
    source_ref: Annotated[list[str] | None, typer.Option(help="Only these assets. Repeatable.")] = None,
    limit: Annotated[int | None, typer.Option(min=1, help="Max assets to annotate this run.")] = None,
    model: Annotated[str | None, typer.Option(help="claude model alias. Default: URBEX_LLM_MODEL.")] = None,
    dry_run: Annotated[bool, typer.Option(help="Only count the LLM calls a full run would make.")] = False,
    until: Annotated[
        str | None,
        typer.Option(help="HH:MM local time: make no model call after it (e.g. 07:00 for an overnight run)."),
    ] = None,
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
        if settings.understanding_recheck:  # one per tile with places a pass missed, then judging the new ones
            tiles = sum(len(crop_boxes(a.width, a.height)) for a in assets)
            judge_calls += f" + up to {tiles} recheck call(s)"
        typer.echo(
            f"{len(assets)} asset(s): up to {crops} crop call(s) + {paged} page-kind call(s){judge_calls}, "
            "minus anything cached or found not to be a map"
        )
        return

    deadline = next_time(until, datetime.now()) if until else None

    def client(name: str) -> ClaudeCli:
        return ClaudeCli(
            name,
            effort=settings.llm_effort,
            timeout_s=settings.llm_timeout_s,
            usage_limit_wait_s=settings.llm_usage_limit_wait_s,
            deadline=deadline,
        )

    llm = client(model or settings.llm_model)
    out_dir = settings.processed_dir / STAGE_NAME
    cache = ResponseCache(out_dir / "llm_cache")
    judge = Judge(llm, client(settings.llm_tie_breaker_model), cache) if settings.understanding_judge else None
    rechecker = Rechecker(llm, cache) if settings.understanding_recheck and passes > 1 else None
    annotator = Annotator(llm, cache, passes=passes, judge=judge, rechecker=rechecker)
    try:
        report = annotate_assets(assets, settings.raw_dir, out_dir, annotator, limit=limit)
    except DeadlineReached as stop:
        log.info("understanding stopped at --until: %s", stop)
        typer.echo(f"Stopped at {until} ({stop}). Run the same command to resume: replies so far are cached.")
        return
    typer.echo(
        f"{report.annotated} annotated, {report.skipped} already done, {report.non_map} not a map; "
        f"{report.pois} POIs, {report.needs_review} need review"
    )


def next_time(text: str, now: datetime) -> datetime:
    """The next local time `HH:MM` after `now` (today if still ahead, else tomorrow)."""
    try:
        clock = time.fromisoformat(text)
    except ValueError as err:
        raise typer.BadParameter(f"expected HH:MM, got {text!r}", param_hint="--until") from err
    target = datetime.combine(now.date(), clock)
    return target if target > now else target + timedelta(days=1)
