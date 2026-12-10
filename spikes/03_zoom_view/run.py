"""Spike 03: does a zoomed view of the same map help stage 2? (uses quota; replies cached, resumable)

Same model and effort as production (opus, medium); only the view changes (ViCrop, arXiv 2502.17422:
models usually look at the right place but miss small detail; enlarging the region helps).

- B: baseline, the 2 offset-grid passes at native scale (replayed from spike 02's runs g0–g2: free).
- Z: tiled zoom — the page cut into overlapping 576 px windows, each enlarged to 1024 px, same prompt.
- B+Z: B and Z merged as 3 views; confidence = share of views that found the place.
- R: targeted zoom — a 384 px window centred on each POI B left in review, enlarged to 1024 px;
  the POI is confirmed if the zoom finds the same kind of place within 40 px, and takes its label.

    uv run python -u spikes/03_zoom_view/run.py --run g0

Writes data/processed/understanding/spike03/results_<run>.json and prints a summary.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Any

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.fakes import load_ground_truth, match_ground_truth, store_understanding_fixture  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.contracts.map_annotation import ICON_GROUPS, MapAnnotation, POICandidate  # noqa: E402
from urbex_mapping.contracts.raw_map_asset import RawMapAsset  # noqa: E402
from urbex_mapping.understanding.annotate import Annotator  # noqa: E402
from urbex_mapping.understanding.extract import CropDetection, ResponseCache, detect_pois  # noqa: E402
from urbex_mapping.understanding.merge import PageDetection, merge_detections  # noqa: E402
from urbex_mapping.understanding.tiling import crop_boxes, pass_offset  # noqa: E402

PROCESSED = get_settings().processed_dir / "understanding"
CROSS_PX = (613, 377)
CROSS_LABEL = "黑石砦址"
MOMOYAMA = load_ground_truth("momoyama")
IMAGES = {
    "momoyama": "ndl_1118645_6_momoyama_1024.jpg",
    "terrain_only": "synthetic_cross_terrain_only.jpg",
    "on_map": "synthetic_cross_on_map.jpg",
}
MODEL_PX = 1024
TILE_PX, TILE_STEP_PX = 576, 448  # 1.78× zoom, 128 px overlap
REVIEW_WINDOW_PX = 384  # 2.67× zoom
CONFIRM_PX = 40
# R costs one call per review POI; on_map has 23–43 of them and only one known answer (the ×).
REVIEW_IMAGES = ("momoyama", "terrain_only")


Box = tuple[int, int, int, int]


def _windows(width: int, height: int) -> list[Box]:
    def starts(total: int) -> list[int]:
        return sorted({0, *range(0, max(total - TILE_PX, 0), TILE_STEP_PX), max(total - TILE_PX, 0)})

    return [(x, y, min(x + TILE_PX, width), min(y + TILE_PX, height)) for y in starts(height) for x in starts(width)]


def zoomed(
    page: Image.Image, box: Box, asset: RawMapAsset, llm: ClaudeCli, cache: ResponseCache, salt: str
) -> list[tuple[int, int, CropDetection]]:
    """Detections in an enlarged window, mapped back to page pixels."""
    window = page.crop(box)
    scale = MODEL_PX / max(window.size)
    big = window.resize((round(window.width * scale), round(window.height * scale)), Image.Resampling.LANCZOS)
    found = detect_pois(big, asset, llm, cache, salt=salt)
    return [(box[0] + round(d.x / scale), box[1] + round(d.y / scale), d) for d in found]


def baseline_detections(
    page: Image.Image, asset: RawMapAsset, llm: ClaudeCli, cache: ResponseCache
) -> list[PageDetection]:
    """The production 2-pass detections, from spike 02's cache (identical crops, prompts and keys)."""
    return [
        PageDetection(p, i, box[0] + d.x, box[1] + d.y, d)
        for p in range(2)
        for i, box in enumerate(crop_boxes(*page.size, offset_px=pass_offset(p, 2)))
        for d in detect_pois(page.crop(box), asset, llm, cache, salt=f"pass{p}")
    ]


def _annotation(asset: RawMapAsset, pois: list[POICandidate]) -> MapAnnotation:
    return MapAnnotation.model_validate(
        {
            "source_ref": asset.source_ref,
            "asset_content_hash": asset.content_hash,
            "page_kind": "map",
            "legend": [],
            "pois": [p.model_dump() for p in pois],
            "annotated_at": "2026-12-09T00:00:00Z",
            "stage_version": "spike03",
        }
    )


def score(name: str, pois: list[POICandidate]) -> dict[str, Any]:
    accepted = [p for p in pois if p.review_status == "auto_accepted"]
    out: dict[str, Any] = {"pois": len(pois), "accepted": len(accepted)}
    if name == "momoyama":
        found = match_ground_truth(_annotation_stub(pois), MOMOYAMA)
        located = [t for t in MOMOYAMA if found[t.label] is not None]
        out["located"] = len(located)
        out["read"] = sum(t.reads(found[t.label]) for t in MOMOYAMA)
        out["truth_accepted"] = sum(
            (poi := found[t.label]) is not None and poi.review_status == "auto_accepted" for t in MOMOYAMA
        )
        out["readings"] = {t.label: (poi.label_text if (poi := found[t.label]) else None) for t in MOMOYAMA}
    else:
        near = [p for p in pois if math.dist(p.pixel_xy, CROSS_PX) <= 40]
        out["cross_found"] = len(near)
        out["cross_label"] = [p.label_text for p in near]
        out["cross_accepted"] = sum(p.review_status == "auto_accepted" for p in near)
    return out


_STUB: RawMapAsset | None = None


def _annotation_stub(pois: list[POICandidate]) -> MapAnnotation:
    assert _STUB is not None
    return _annotation(_STUB, pois)


def with_accept_rule(pois: list[POICandidate], min_confidence: float) -> list[POICandidate]:
    return [
        p.model_copy(update={"review_status": "auto_accepted" if p.confidence >= min_confidence else "needs_review"})
        for p in pois
    ]


def review_by_zoom(
    page: Image.Image, pois: list[POICandidate], asset: RawMapAsset, llm: ClaudeCli, cache: ResponseCache
) -> tuple[list[POICandidate], list[dict[str, Any]]]:
    log: list[dict[str, Any]] = []
    out: list[POICandidate] = []
    half = REVIEW_WINDOW_PX // 2
    for poi in pois:
        if poi.review_status != "needs_review":
            out.append(poi)
            continue
        x, y = poi.pixel_xy
        left = min(max(x - half, 0), max(page.width - REVIEW_WINDOW_PX, 0))
        top = min(max(y - half, 0), max(page.height - REVIEW_WINDOW_PX, 0))
        box = (left, top, min(left + REVIEW_WINDOW_PX, page.width), min(top + REVIEW_WINDOW_PX, page.height))
        found = zoomed(page, box, asset, llm, cache, salt="review")
        same = [
            (math.dist((fx, fy), poi.pixel_xy), d)
            for fx, fy, d in found
            if math.dist((fx, fy), poi.pixel_xy) <= CONFIRM_PX
            and (ICON_GROUPS[d.category] == ICON_GROUPS[poi.icon_class] or (d.label and d.label == poi.label_text))
        ]
        best = min(same, key=lambda s: s[0])[1] if same else None
        log.append(
            {
                "poi": poi.poi_id,
                "before": [poi.label_text, poi.icon_class],
                "zoom": [best.label, best.category] if best else None,
            }
        )
        if best is None:
            out.append(poi)
            continue
        out.append(
            poi.model_copy(update={"review_status": "auto_accepted", "label_text": best.label or poi.label_text})
        )
    return out, log


def main() -> None:
    global _STUB
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True, help="spike 02 run tag whose cache holds the baseline (g0, g1, g2)")
    args = parser.parse_args()

    out_dir = PROCESSED / "spike03"
    cache = ResponseCache(PROCESSED / "spike02" / "compare" / f"llm_cache_{args.run}")
    llm = ClaudeCli("opus", effort="medium")
    results: dict[str, Any] = {}
    for name, filename in IMAGES.items():
        raw = PROCESSED / "spike02" / "compare" / "raw" / name
        asset = store_understanding_fixture(raw, filename, source_ref=f"compare:{name}")
        _STUB = asset
        with Image.open(raw / asset.local_path) as image:
            page = image.convert("RGB")
        prefix = asset.content_hash[:12]

        base = baseline_detections(page, asset, llm, cache)
        zoom = [
            PageDetection(2, i, x, y, d)
            for i, box in enumerate(_windows(*page.size))
            for x, y, d in zoomed(page, box, asset, llm, cache, salt="zoom")
        ]
        b = merge_detections(base, passes=2, id_prefix=prefix)
        assert b == Annotator(llm, cache, passes=2).annotate(asset, raw / asset.local_path).pois  # replay is faithful
        z = merge_detections([PageDetection(0, d.crop_index, d.page_x, d.page_y, d.detection) for d in zoom],
                             passes=1, id_prefix=prefix)  # fmt: skip
        bz = merge_detections(base + zoom, passes=3, id_prefix=prefix)
        row: dict[str, Any] = {
            "B": score(name, b),
            "Z": score(name, z),
            "B+Z all 3": score(name, with_accept_rule(bz, 1.0)),
            "B+Z 2 of 3": score(name, with_accept_rule(bz, 2 / 3)),
        }
        if name in REVIEW_IMAGES:
            reviewed, log = review_by_zoom(page, b, asset, llm, cache)
            row["B+R"] = score(name, reviewed)
            row["R log"] = log
        results[name] = row
        summary = {k: v for k, v in row.items() if k != "R log"}
        print(args.run, name, json.dumps(summary, ensure_ascii=False), flush=True)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / f"results_{args.run}.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main()
