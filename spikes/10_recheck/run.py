"""Spike 10: does a second look confirm the places one pass missed, without saying yes to anything circled?

京都近傍 7 (stanford:xk687yp0207), production stage 2 replayed from its cache (no detection calls). On 10
tiles, every place one pass missed is circled for the production recheck prompt, plus 3 decoys per tile:
spots ≥100 px from every detection of either pass (blank paper, contours, fields — or a place both passes
missed). Real opus calls (~10). Writes results.json and the marked tiles for a visual check.

    uv run python -u spikes/10_recheck/run.py
"""

from __future__ import annotations

import json
import math
import random
import sys
from collections import Counter
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import FakeLlm  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.common.logging import configure_logging  # noqa: E402
from urbex_mapping.contracts.map_annotation import POICandidate  # noqa: E402
from urbex_mapping.contracts.raw_map_asset import read_raw_assets  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache, detect_pois  # noqa: E402
from urbex_mapping.understanding.merge import PageDetection, group_detections, merge_groups, sightings  # noqa: E402
from urbex_mapping.understanding.recheck import Rechecker  # noqa: E402
from urbex_mapping.understanding.tiling import crop_boxes, marked_tile, pass_offset, tile_of_each, to_page  # noqa: E402

SETTINGS = get_settings()
OUT = SETTINGS.processed_dir / "understanding" / "spike10"
TILES, DECOYS, CLEAR_PX = 10, 3, 100


def _no_call(text: str, images: object) -> str:
    raise RuntimeError("not cached")


def main() -> None:
    configure_logging(SETTINGS)
    OUT.mkdir(parents=True, exist_ok=True)
    asset = next(a for a in read_raw_assets(SETTINGS.raw_dir) if a.source_ref == "stanford:xk687yp0207")
    with Image.open(SETTINGS.raw_dir / asset.local_path) as image:
        page = image.convert("RGB")
    replay = FakeLlm(_no_call, model="opus/effort:medium")
    cache = ResponseCache(SETTINGS.processed_dir / "understanding" / "llm_cache")
    detections = [
        PageDetection(p, i, *to_page(box, d.x, d.y), d)
        for p in range(2)
        for i, box in enumerate(crop_boxes(*page.size, offset_px=pass_offset(p, 2)))
        for d in detect_pois(page.crop(box), asset, replay, cache, salt=f"pass{p}")
    ]
    groups = group_detections(detections)
    pois = merge_groups(groups, passes=2, id_prefix="x")
    seen = {p.poi_id: sightings(g) for p, g in zip(pois, groups, strict=True)}
    one_pass = [p for p in pois if len(seen[p.poi_id].passes) == 1]
    print(f"{len(pois)} places, {len(one_pass)} seen by one pass")
    tiles = sorted(tile_of_each(page.size, one_pass, [p.pixel_xy for p in one_pass]).items())
    tiles = [t for t in tiles if len(t[1]) >= 3]
    chosen = tiles[:: max(1, len(tiles) // TILES)][:TILES]
    rng = random.Random(10)
    points = [(d.page_x, d.page_y) for d in detections]
    llm = ClaudeCli("opus", effort="medium", timeout_s=900, usage_limit_wait_s=3600)
    rechecker = Rechecker(llm, ResponseCache(OUT / "llm_cache"))
    rows = []
    for t, (box, places) in enumerate(chosen):
        decoys: list[POICandidate] = []
        while len(decoys) < DECOYS:
            xy = (rng.randint(box[0] + 60, box[2] - 60), rng.randint(box[1] + 60, box[3] - 60))
            if all(math.dist(xy, q) >= CLEAR_PX for q in points):
                decoys.append(places[0].model_copy(update={"poi_id": f"decoy-{t}-{len(decoys)}", "pixel_xy": xy}))
        circled = sorted(places + decoys, key=lambda p: (p.pixel_xy[1], p.pixel_xy[0]))
        answers = rechecker._ask("spike10", asset, page, box, circled)
        marked_tile(page, box, [p.pixel_xy for p in circled]).save(OUT / f"tile_{t}.png")
        for n, p in enumerate(circled, start=1):
            check = answers[p.poi_id]
            rows.append(
                {
                    "tile": t, "n": n, "decoy": p.poi_id.startswith("decoy"), "present": check.present,
                    "category": check.category, "label": None if p.poi_id.startswith("decoy") else p.label_text,
                    "icon_class": None if p.poi_id.startswith("decoy") else p.icon_class,
                }
            )  # fmt: skip
        print(f"tile {t} {box}: {[(r['n'], r['decoy'], r['present']) for r in rows if r['tile'] == t]}", flush=True)
    (OUT / "results.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    print("real:", Counter(r["present"] for r in rows if not r["decoy"]))
    print("decoys:", Counter(r["present"] for r in rows if r["decoy"]))


if __name__ == "__main__":
    main()
