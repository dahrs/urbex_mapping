"""Spike 07, part 1: production stage 2 (chars-first + judge) on a whole sheet. Uses quota (~240 calls).

Stanford xk687yp0207 (京都東南部 1:25,000, surveyed 1922, revised 1927–31, public domain), fetched
at half size (7320 px wide: names ~20–30 px tall, still readable per spike 04). Writes the
MapAnnotation to data/processed/understanding/spike07/annotation.json; replies are cached, so a
re-run is free and an interrupted run resumes.

    uv run python -u spikes/07_sheet_georef/annotate_sheet.py [--dry-run]
"""

from __future__ import annotations

import argparse
import sys
import time
import urllib.request
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import store_raw_asset  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.common.logging import configure_logging  # noqa: E402
from urbex_mapping.understanding.annotate import Annotator  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache  # noqa: E402
from urbex_mapping.understanding.judge import Judge  # noqa: E402
from urbex_mapping.understanding.tiling import crop_boxes  # noqa: E402

OUT = get_settings().processed_dir / "understanding" / "spike07"
IIIF = "https://stacks.stanford.edu/image/iiif/xk687yp0207%2Fxk687yp0207_00_0001"
WIDTH_PX = 7320  # half of 14640
TITLE, YEAR = "二万五千分一地形圖 京都東南部", 1922


def fetch_sheet() -> Path:
    path = OUT / f"stf_xk687yp0207_{WIDTH_PX}.jpg"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        request = urllib.request.Request(
            f"{IIIF}/full/{WIDTH_PX},/0/default.jpg", headers={"User-Agent": "urbex-mapping-research/0.1"}
        )
        with urllib.request.urlopen(request, timeout=300) as response:
            path.write_bytes(response.read())
        time.sleep(1)
    return path


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    settings = get_settings()
    configure_logging(settings)
    with Image.open(fetch_sheet()) as image:
        page = image.convert("RGB")
    tiles = len(crop_boxes(*page.size))
    print(f"sheet {page.size}: {tiles} tiles/pass -> ~{2 * tiles} detection + ~{2 * tiles} judge calls", flush=True)
    if args.dry_run:
        return
    asset = store_raw_asset(OUT / "raw", page, source_ref="stanford:xk687yp0207:half", title=TITLE, edition_year=YEAR)
    opus = ClaudeCli("opus", effort="medium", timeout_s=settings.llm_timeout_s)
    sonnet = ClaudeCli(settings.llm_tie_breaker_model, effort="medium", timeout_s=settings.llm_timeout_s)
    cache = ResponseCache(OUT / "llm_cache")
    annotation = Annotator(opus, cache, passes=2, judge=Judge(opus, sonnet, cache)).annotate(
        asset, OUT / "raw" / asset.local_path
    )
    (OUT / "annotation.json").write_text(annotation.model_dump_json(indent=1), "utf-8")
    # Same detections without the judge (all cached by now): the stage 3 spike compares both.
    plain = Annotator(opus, cache, passes=2).annotate(asset, OUT / "raw" / asset.local_path)
    (OUT / "annotation_no_judge.json").write_text(plain.model_dump_json(indent=1), "utf-8")
    accepted = sum(p.review_status == "auto_accepted" for p in annotation.pois)
    print(f"{len(annotation.pois)} POIs, {accepted} accepted", flush=True)


if __name__ == "__main__":
    main()
