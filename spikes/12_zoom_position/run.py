"""Spike 12: does a zoomed second look put a POI on its symbol, closer to the modern feature?

For every POI of one sheet that stage 4 matched by name or height (so its modern feature is known), a 256 px
window around stage 2's position, enlarged 3× with a grid, is shown to the stage 2 model, which gives the
centre of the place's symbol. Distances to the matched feature, back-projected onto the sheet through the
sheet's fit, are compared before and after. Replies are cached under data/raw/cache/spike12/.

    uv run python spikes/12_zoom_position/run.py "京都近傍 14"
"""

from __future__ import annotations

import json
import math
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from pydantic import BaseModel

from urbex_mapping.common.claude_cli import ClaudeCli, parse_json_object
from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.gsi import GsiGazetteer
from urbex_mapping.common.http import PoliteFetcher
from urbex_mapping.common.osm import CombinedGazetteer
from urbex_mapping.common.osm_extract import OsmExtractGazetteer
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.map_diff import MapDiff
from urbex_mapping.contracts.raw_map_asset import read_raw_assets
from urbex_mapping.understanding.extract import ResponseCache, png_bytes

WINDOW_PX = 256
ZOOM = 3
GRID_STEP = 64  # display px: ~21 native px
PROMPT = (Path(__file__).parent / "prompt.md").read_text("utf-8")


class Reply(BaseModel):
    found: bool
    x: int | None
    y: int | None
    symbol: str


def grid(image: Image.Image, step: int) -> Image.Image:
    from PIL import ImageDraw, ImageFont

    overlay = Image.new("RGBA", image.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default(size=13)
    for v in range(step, image.width, step):
        draw.line([(v, 0), (v, image.height)], fill=(255, 0, 0, 90))
        draw.text((v + 2, 2), str(v), fill=(255, 0, 0, 200), font=font)
        draw.line([(0, v), (image.width, v)], fill=(0, 0, 255, 90))
        draw.text((2, v + 2), str(v), fill=(0, 0, 255, 200), font=font)
    return Image.alpha_composite(image.convert("RGBA"), overlay).convert("RGB")


def main(title: str) -> None:
    st = get_settings()
    asset = next(a for a in read_raw_assets(st.raw_dir) if a.title.endswith(title))
    h = asset.content_hash
    geo = GeoreferencedMap.model_validate_json((st.processed_dir / "georeference" / f"{h}.json").read_text("utf-8"))
    diff = MapDiff.model_validate_json((st.processed_dir / "diff" / f"{h}.json").read_text("utf-8"))
    ann = MapAnnotation.model_validate_json((st.processed_dir / "understanding" / f"{h}.json").read_text("utf-8"))
    pois = {p.poi_id: p for p in ann.pois}
    assert geo.pixel_to_lonlat is not None
    a, b, c, d, e, f = geo.pixel_to_lonlat
    to_px = np.linalg.inv(np.array([[a, b], [d, e]]))
    m_per_px = math.sqrt(abs(a * e - b * d) * 91_300 * 110_900)

    lons = [p[0] for p in diff.footprint_lonlat]
    lats = [p[1] for p in diff.footprint_lonlat]
    area = BBox(min(lons) - 0.01, min(lats) - 0.01, max(lons) + 0.01, max(lats) + 0.01)
    fetcher = PoliteFetcher(st.user_agent, st.http_min_interval_s, st.http_timeout_s, obey_robots=False)
    gsi = GsiGazetteer(fetcher, st.processed_dir / "diff" / "gsi_cache")
    assert st.osm_extract_path is not None
    features = {x.ref: x for x in CombinedGazetteer(OsmExtractGazetteer(st.osm_extract_path), gsi).features(area)}

    llm = ClaudeCli(st.llm_model, effort=st.llm_effort, timeout_s=st.llm_timeout_s)
    cache = ResponseCache(st.raw_dir / "cache" / "spike12")
    with Image.open(st.raw_dir / asset.local_path) as image:
        page = image.convert("RGB")
    rows = []
    for entry in diff.entries:
        if entry.match_kind not in ("name", "height") or entry.match is None or entry.poi_id is None:
            continue
        feature = features.get(entry.match.ref)
        if feature is None:
            continue
        poi = pois[entry.poi_id]
        fx, fy = (float(v) for v in to_px @ np.array([feature.lonlat[0] - c, feature.lonlat[1] - f]))
        px, py = poi.pixel_xy
        left, top = round(px - WINDOW_PX / 2), round(py - WINDOW_PX / 2)
        crop = page.crop((left, top, left + WINDOW_PX, top + WINDOW_PX)).resize((WINDOW_PX * ZOOM,) * 2)
        prompt = PROMPT.format(
            size=WINDOW_PX * ZOOM,
            step=GRID_STEP,
            kind=poi.icon_class,
            symbol=poi.symbol or "none",
            label=poi.label_text or "none",
            description=poi.description or "",
        )
        image_png = png_bytes(grid(crop, GRID_STEP))
        reply = cache.get_or_ask(llm, prompt, image_png, lambda t: Reply.model_validate(parse_json_object(t)))
        before = math.hypot(fx - px, fy - py)
        after = None
        if reply.found and reply.x is not None and reply.y is not None:
            rx, ry = left + reply.x / ZOOM, top + reply.y / ZOOM
            after = math.hypot(fx - rx, fy - ry)
        rows.append(
            {
                "poi_id": poi.poi_id,
                "match": entry.match_kind,
                "icon_class": poi.icon_class,
                "symbol": poi.symbol,
                "label": poi.label_text,
                "before_px": round(before, 1),
                "after_px": None if after is None else round(after, 1),
                "moved_px": None if after is None else round(math.hypot(rx - px, ry - py), 1),
                "seen": reply.symbol,
                "stage2_xy": [px, py],
                "zoom_xy": None if after is None else [round(rx, 1), round(ry, 1)],
                "feature_xy": [round(fx, 1), round(fy, 1)],
            }
        )
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    out = Path(__file__).parent / f"results-{title.replace(' ', '_')}.json"
    out.write_text(json.dumps(rows, ensure_ascii=False, indent=1), "utf-8")
    report(rows, m_per_px)


def report(rows: list[dict[str, object]], m_per_px: float) -> None:
    found = [r for r in rows if r["after_px"] is not None]
    print(f"\n{len(rows)} POIs, symbol located in {len(found)}; m/px {m_per_px:.2f}")
    for name, subset in (("all", found), *((k, [r for r in found if r["match"] == k]) for k in ("height", "name"))):
        if not subset:
            continue
        b = np.array([r["before_px"] for r in subset], float) * m_per_px
        a = np.array([r["after_px"] for r in subset], float) * m_per_px
        mv = np.array([r["moved_px"] for r in subset], float) * m_per_px
        print(
            f"{name:<7} n={len(subset):>2}  before median {np.median(b):4.0f} m p90 {np.percentile(b, 90):4.0f}"
            f" | after median {np.median(a):4.0f} m p90 {np.percentile(a, 90):4.0f}"
            f" | closer {np.mean(a < b):4.0%} | moved median {np.median(mv):3.0f} m"
        )


if __name__ == "__main__":
    main(sys.argv[1])
