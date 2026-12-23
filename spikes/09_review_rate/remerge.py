"""Spike 09, part 2: the sheet re-merged with stage 2 code version 8 (spike 09's merge fixes), no judge.

Replays spike 07's cached detections (no model calls) and writes annotation_v8_no_judge.json next to spike 07's
annotations, then reports how many places are accepted and how many judge calls the new accepted set needs.
With --judge, also runs the judge for real (opus + sonnet, ~75 calls; cached) -> annotation_v8.json.

    uv run python -u spikes/09_review_rate/remerge.py [--judge]
"""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import FakeLlm, store_raw_asset  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.common.logging import configure_logging  # noqa: E402
from urbex_mapping.contracts.map_annotation import MapAnnotation  # noqa: E402
from urbex_mapping.understanding.annotate import Annotator  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache  # noqa: E402
from urbex_mapping.understanding.judge import Judge, is_judged  # noqa: E402
from urbex_mapping.understanding.tiling import tile_of_each  # noqa: E402

sys.path.insert(0, str(Path(__file__).parent))
from analyse import OUT, TITLE, YEAR, _no_call  # noqa: E402


def main() -> None:
    with Image.open(OUT / "stf_xk687yp0207_7320.jpg") as image:
        page = image.convert("RGB")
    asset = store_raw_asset(OUT / "raw", page, source_ref="stanford:xk687yp0207:half", title=TITLE, edition_year=YEAR)
    cache = ResponseCache(OUT / "llm_cache")
    v8 = Annotator(FakeLlm(_no_call, model="opus/effort:medium"), cache, passes=2).annotate(
        asset, OUT / "raw" / asset.local_path
    )
    (OUT / "annotation_v8_no_judge.json").write_text(v8.model_dump_json(indent=1), "utf-8")
    old = MapAnnotation.model_validate_json((OUT / "annotation_no_judge.json").read_text("utf-8"))
    for name, a in (("v7", old), ("v8", v8)):
        status = Counter(p.review_status for p in a.pois)
        judged = [p for p in a.pois if is_judged(p)]
        print(f"{name}: {len(a.pois)} places, {status['auto_accepted']} accepted, {len(judged)} to judge")
    judged = [p for p in v8.pois if is_judged(p)]
    tiles = tile_of_each(page.size, judged, [p.pixel_xy for p in judged])
    print(f"v8 judge: {len(tiles)} tiles -> >= {2 * len(tiles)} calls (all new: the judged set changed)")
    if "--judge" in sys.argv:
        settings = get_settings()
        configure_logging(settings)
        opus = ClaudeCli("opus", effort="medium", timeout_s=settings.llm_timeout_s)
        sonnet = ClaudeCli(settings.llm_tie_breaker_model, effort="medium", timeout_s=settings.llm_timeout_s)
        judged = Annotator(opus, cache, passes=2, judge=Judge(opus, sonnet, cache)).annotate(
            asset, OUT / "raw" / asset.local_path
        )
        (OUT / "annotation_v8.json").write_text(judged.model_dump_json(indent=1), "utf-8")
        accepted = sum(p.review_status == "auto_accepted" for p in judged.pois)
        print(f"v8 + judge: {len(judged.pois)} places, {accepted} accepted", flush=True)


if __name__ == "__main__":
    main()
