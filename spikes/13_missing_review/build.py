"""Spike 13: how many priority-1 "missing" places are really lost? Builds a review page for a random sample.

Draws `SAMPLE` of stage 4's priority-1 missing places at random. Each gets the old sheet, today's GSI standard
map and its aerial photo, all cut to the same ground square and marked with the place's search radius. Writes
`data/raw/cache/spike13/page/` (index.html, items.json, img/), published as a private page whose verdicts
`score.py` reads back. GSI tiles are cached under data/raw/cache/spike13/tiles/.

    uv run python spikes/13_missing_review/build.py
"""

from __future__ import annotations

import io
import json
import math
import random
from pathlib import Path

from PIL import Image, ImageDraw

from urbex_mapping.common.config import get_settings
from urbex_mapping.common.http import PoliteFetcher
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.map_diff import MapDiff
from urbex_mapping.contracts.raw_map_asset import read_raw_assets

SAMPLE = 40
SEED = 13
SIDE_M = 800.0  # ground square shown, about three radii across
OUT_PX = 480
# GSI layer, zoom, file type: the aerial photo at ~1 m/px; the standard map (地理院地図, the army survey's
# successor, same symbols) at the zoom its symbols and names are drawn for.
LAYERS = {"photo": ("seamlessphoto", 17, "jpg"), "map": ("std", 16, "png")}
TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/{layer}/{z}/{x}/{y}.{ext}"
TILE_PX = 256
RED = (220, 40, 30)
HERE = Path(__file__).parent


def tile_xy(lon: float, lat: float, z: int) -> tuple[float, float]:
    """Fractional web-mercator tile coordinates."""
    n = 2**z
    lat_r = math.radians(lat)
    return (lon + 180) / 360 * n, (1 - math.asinh(math.tan(lat_r)) / math.pi) / 2 * n


def today(fetcher: PoliteFetcher, cache: Path, layer: str, lon: float, lat: float) -> Image.Image:
    """A GSI layer (`LAYERS`), SIDE_M square around the point."""
    name, zoom, ext = LAYERS[layer]
    m_per_px = 40_075_016.7 * math.cos(math.radians(lat)) / (2**zoom * TILE_PX)
    half_px = SIDE_M / m_per_px / 2
    cx, cy = (v * TILE_PX for v in tile_xy(lon, lat, zoom))
    x0, y0, x1, y1 = cx - half_px, cy - half_px, cx + half_px, cy + half_px
    canvas = Image.new("RGB", (math.ceil(x1 - x0), math.ceil(y1 - y0)), (200, 200, 200))
    for tx in range(int(x0 // TILE_PX), int(x1 // TILE_PX) + 1):
        for ty in range(int(y0 // TILE_PX), int(y1 // TILE_PX) + 1):
            path = cache / f"{name}_{zoom}_{tx}_{ty}.{ext}"
            if not path.exists():
                url = TILE_URL.format(layer=name, z=zoom, x=tx, y=ty, ext=ext)
                path.write_bytes(fetcher.get(url).expect_ok().body)
            with Image.open(path) as tile:
                canvas.paste(tile.convert("RGB"), (round(tx * TILE_PX - x0), round(ty * TILE_PX - y0)))
    return canvas.resize((OUT_PX, OUT_PX), Image.Resampling.LANCZOS)


def old_sheet(page: Image.Image, xy: tuple[int, int], m_per_px: float) -> Image.Image:
    half = SIDE_M / m_per_px / 2
    x, y = xy
    crop = page.crop((round(x - half), round(y - half), round(x + half), round(y + half)))
    return crop.convert("RGB").resize((OUT_PX, OUT_PX), Image.Resampling.LANCZOS)


def mark(image: Image.Image, radius_m: float) -> bytes:
    """The radius as a dashed-looking thin ring and the point as a small cross; JPEG bytes."""
    draw = ImageDraw.Draw(image)
    c = OUT_PX / 2
    r = radius_m / (SIDE_M / OUT_PX)
    draw.ellipse((c - r, c - r, c + r, c + r), outline=RED, width=2)
    for dx, dy in ((1, 0), (0, 1)):
        draw.line((c - 9 * dx, c - 9 * dy, c + 9 * dx, c + 9 * dy), fill=RED, width=3)
    buffer = io.BytesIO()
    image.save(buffer, "JPEG", quality=80)
    return buffer.getvalue()


def main() -> None:
    st = get_settings()
    out = st.raw_dir / "cache" / "spike13"
    page_dir, tiles = out / "page", out / "tiles"
    (page_dir / "img").mkdir(parents=True, exist_ok=True)
    tiles.mkdir(parents=True, exist_ok=True)
    fetcher = PoliteFetcher(st.user_agent, st.http_min_interval_s, st.http_timeout_s, obey_robots=False)

    pool = []
    assets = {a.content_hash: a for a in read_raw_assets(st.raw_dir)}
    for path in sorted((st.processed_dir / "diff").glob("[0-9a-f]*.json")):
        diff = MapDiff.model_validate_json(path.read_text("utf-8"))
        for entry in diff.entries:
            if entry.status == "missing_in_modern" and entry.highlight_priority == 1:
                pool.append((path.stem, entry))
    sample = random.Random(SEED).sample(pool, SAMPLE)

    items = []
    pages: dict[str, Image.Image] = {}
    for n, (h, entry) in enumerate(sorted(sample, key=lambda s: (assets[s[0]].title, s[1].poi_id or "")), 1):
        asset = assets[h]
        geo = GeoreferencedMap.model_validate_json((st.processed_dir / "georeference" / f"{h}.json").read_text())
        ann = MapAnnotation.model_validate_json((st.processed_dir / "understanding" / f"{h}.json").read_text())
        poi = next(p for p in ann.pois if p.poi_id == entry.poi_id)
        assert geo.pixel_to_lonlat is not None and entry.uncertainty_radius_m is not None
        a, b, _, d, e, _ = geo.pixel_to_lonlat
        sheet_m_per_px = math.sqrt(abs(a * e - b * d) * 111_320 * 111_320 * math.cos(math.radians(entry.lonlat[1])))
        if h not in pages:
            with Image.open(st.raw_dir / asset.local_path) as image:
                pages[h] = image.convert("RGB")
        lon, lat = entry.lonlat
        key = f"p{n:02d}"
        old = mark(old_sheet(pages[h], poi.pixel_xy, sheet_m_per_px), entry.uncertainty_radius_m)
        (page_dir / "img" / f"{key}_old.jpg").write_bytes(old)
        for layer, suffix in (("photo", "new"), ("map", "map")):
            image = mark(today(fetcher, tiles, layer, lon, lat), entry.uncertainty_radius_m)
            (page_dir / "img" / f"{key}_{suffix}.jpg").write_bytes(image)
        items.append(
            {
                "key": key,
                "ref": f"{asset.source_ref}|{entry.poi_id}",
                "sheet": asset.title.split("圖")[-1].strip(),
                "kind": entry.icon_class,
                "label": entry.label,
                "description": entry.description,
                "confirmed": entry.review_status != "needs_review",
                "osm_gap": entry.likely_osm_gap,
                "radius_m": round(entry.uncertainty_radius_m),
                "lat": round(lat, 6),
                "lon": round(lon, 6),
            }
        )
        print(key, items[-1]["sheet"], entry.icon_class, entry.label, flush=True)
    (page_dir / "items.json").write_text(json.dumps(items, ensure_ascii=False, indent=1) + "\n", "utf-8")
    (page_dir / "index.html").write_text((HERE / "page.html").read_text("utf-8"), "utf-8")
    print(f"{len(items)} places from {len(pool)}; page in {page_dir}")


if __name__ == "__main__":
    main()
