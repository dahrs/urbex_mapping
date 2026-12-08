"""Spike: can stage 2 find a single drawn × on a synthetic map, and how far off is it in metres?

Ground truth is exact because the map is built here: a 1024 px Web-Mercator window of GSI tiles
(地理院タイル, free with attribution) at a known lon/lat, fake terrain drawn over it, a black × and
a fictional name at a chosen pixel. Two variants: `terrain_only` (no real map under the terrain) and
`on_map` (real GSI map under it). Runs the real stage-2 Annotator (claude CLI, uses quota). Usage:

    uv run python spikes/02_synthetic_cross/run.py [--model opus] [--effort medium] [--record]

--record also copies the image and the replies into data/fixtures/understanding/ for the
acceptance test.
"""

from __future__ import annotations

import argparse
import io
import math
import sys
from collections.abc import Sequence
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.fakes import store_raw_asset  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli, ClaudeReply  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.common.http import build_fetcher  # noqa: E402
from urbex_mapping.understanding.annotate import Annotator  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache  # noqa: E402

ZOOM = 16
TILE = 256
SIZE = 1024
# Fushimi, Kyoto: map center, and where the × goes (pixel in the 1024 px image; off-grid on purpose).
CENTER_LONLAT = (135.7700, 34.9330)
CROSS_PX = (613, 377)
NAME = "黑石砦址"  # fictional ("Kuroishi fort site"), so the model can't fill it in from knowledge
GSI_URL = "https://cyberjapandata.gsi.go.jp/xyz/std/{z}/{x}/{y}.png"
SEED = 7

ROOT = Path(__file__).resolve().parents[2]
FONT = "/usr/share/fonts/opentype/noto/NotoSerifCJK-Regular.ttc"


def lonlat_to_global_px(lon: float, lat: float) -> tuple[float, float]:
    world = TILE * 2**ZOOM
    x = (lon + 180.0) / 360.0 * world
    y = (1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * world
    return x, y


def global_px_to_lonlat(x: float, y: float) -> tuple[float, float]:
    world = TILE * 2**ZOOM
    lon = x / world * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / world))))
    return lon, lat


def metres_between(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat = math.radians((a[1] + b[1]) / 2)
    dx = math.radians(b[0] - a[0]) * math.cos(lat) * 6_371_000
    dy = math.radians(b[1] - a[1]) * 6_371_000
    return math.hypot(dx, dy)


def gsi_window(origin: tuple[int, int]) -> Image.Image:
    fetcher = build_fetcher(get_settings())
    cache = get_settings().raw_dir / "cache" / "gsi"
    ox, oy = origin
    canvas = Image.new("RGB", (SIZE + TILE, SIZE + TILE), "white")
    for tx in range(ox // TILE, (ox + SIZE) // TILE + 1):
        for ty in range(oy // TILE, (oy + SIZE) // TILE + 1):
            path = cache / str(ZOOM) / str(tx) / f"{ty}.png"
            if not path.exists():
                response = fetcher.get(GSI_URL.format(z=ZOOM, x=tx, y=ty))
                if response.status != 200:
                    raise ConnectionError(f"GSI tile {tx},{ty}: HTTP {response.status}")
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(response.body)
            tile = Image.open(path).convert("RGB")
            canvas.paste(tile, (tx * TILE - (ox // TILE) * TILE, ty * TILE - (oy // TILE) * TILE))
    shift = (ox % TILE, oy % TILE)
    return canvas.crop((shift[0], shift[1], shift[0] + SIZE, shift[1] + SIZE))


def fake_terrain(base: Image.Image) -> Image.Image:
    """Contours of a random height field, a winding river and vegetation marks, over `base`."""
    rng = np.random.default_rng(SEED)
    yy, xx = np.mgrid[0:SIZE, 0:SIZE].astype(float)
    height = np.zeros((SIZE, SIZE))
    for _ in range(9):
        cx, cy, r, h = rng.uniform(0, SIZE), rng.uniform(0, SIZE), rng.uniform(80, 300), rng.uniform(-1, 1)
        height += h * np.exp(-((xx - cx) ** 2 + (yy - cy) ** 2) / (2 * r**2))
    band = np.floor(height / 0.08)
    edge = (band != np.roll(band, 1, axis=0)) | (band != np.roll(band, 1, axis=1))
    layer = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
    contour = np.zeros((SIZE, SIZE, 4), dtype=np.uint8)
    contour[edge] = (140, 90, 40, 200)
    layer.alpha_composite(Image.fromarray(contour, "RGBA"))
    draw = ImageDraw.Draw(layer)
    river = [(x, 820 + 60 * math.sin(x / 140) + 20 * math.sin(x / 37)) for x in range(0, SIZE, 4)]
    draw.line(river, fill=(40, 90, 200, 220), width=7)
    for _ in range(260):
        x, y = rng.uniform(0, SIZE), rng.uniform(0, SIZE)
        if math.dist((x, y), CROSS_PX) > 60:
            draw.text((x, y), "ıı", fill=(30, 110, 40, 200), font=ImageFont.load_default(size=14))
    out = base.convert("RGBA")
    out.alpha_composite(layer)
    return out.convert("RGB")


def draw_cross_and_name(image: Image.Image) -> None:
    draw = ImageDraw.Draw(image)
    x, y = CROSS_PX
    arm = 14
    draw.line([(x - arm, y - arm), (x + arm, y + arm)], fill="black", width=5)
    draw.line([(x - arm, y + arm), (x + arm, y - arm)], fill="black", width=5)
    # Vertical (top-to-bottom), so the era's right-to-left horizontal rule doesn't apply.
    font = ImageFont.truetype(FONT, 26)
    for i, char in enumerate(NAME):
        draw.text((x + 22, y - 40 + i * 28), char, fill="black", font=font)


class Recording:
    def __init__(self, inner: ClaudeCli) -> None:
        self.inner, self.replies = inner, []  # type: list[str]

    @property
    def model(self) -> str:
        return self.inner.model

    def ask(self, text: str, images: Sequence[bytes] = (), *, system: str | None = None) -> ClaudeReply:
        reply = self.inner.ask(text, images, system=system)
        self.replies.append(reply.text)
        return reply


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", default="opus")
    parser.add_argument("--effort", default="medium")
    parser.add_argument("--record", action="store_true")
    args = parser.parse_args()

    out_dir = get_settings().processed_dir / "understanding" / "spike02"
    center = lonlat_to_global_px(*CENTER_LONLAT)
    origin = (int(center[0]) - SIZE // 2, int(center[1]) - SIZE // 2)
    truth = global_px_to_lonlat(origin[0] + CROSS_PX[0] + 0.5, origin[1] + CROSS_PX[1] + 0.5)
    m_per_px = 156543.03392 * math.cos(math.radians(truth[1])) / 2**ZOOM
    print(f"truth: pixel {CROSS_PX}, lon/lat {truth[0]:.6f},{truth[1]:.6f}  ({m_per_px:.2f} m/px)")

    variants = {
        "terrain_only": fake_terrain(Image.new("RGB", (SIZE, SIZE), (250, 248, 240))),
        "on_map": fake_terrain(gsi_window(origin)),
    }
    for name, image in variants.items():
        draw_cross_and_name(image)
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=88)
        jpeg = Image.open(io.BytesIO(buffer.getvalue()))
        raw = out_dir / name / "raw"
        asset = store_raw_asset(raw, jpeg, source_ref=f"synthetic:{name}")
        llm = Recording(ClaudeCli(args.model, effort=args.effort))
        annotation = Annotator(llm, ResponseCache(out_dir / "llm_cache"), passes=2).annotate(
            asset, raw / asset.local_path
        )

        print(f"\n[{name}] {len(annotation.pois)} POI(s)")
        best = None
        for poi in annotation.pois:
            dist = math.dist(poi.pixel_xy, CROSS_PX)
            print(
                f"  {poi.pixel_xy} conf={poi.confidence} {poi.icon_class} label={poi.label_text} sym={poi.symbol}"
                f" -> {dist:.0f} px from ×"
            )
            if best is None or dist < best[0]:
                best = (dist, poi)
        if best is not None:
            dist, poi = best
            found = global_px_to_lonlat(origin[0] + poi.pixel_xy[0] + 0.5, origin[1] + poi.pixel_xy[1] + 0.5)
            print(
                f"  closest: {dist:.0f} px = {metres_between(found, truth):.0f} m;"
                f" found {found[0]:.6f},{found[1]:.6f} vs truth {truth[0]:.6f},{truth[1]:.6f}"
            )

        overlay = image.copy()
        draw = ImageDraw.Draw(overlay)
        for poi in annotation.pois:
            px, py = poi.pixel_xy
            draw.ellipse((px - 10, py - 10, px + 10, py + 10), outline="red", width=3)
        (out_dir / name).mkdir(parents=True, exist_ok=True)
        overlay.save(out_dir / name / "overlay.jpg", quality=88)

        if args.record:
            fixtures = ROOT / "data" / "fixtures" / "understanding"
            (fixtures / f"synthetic_cross_{name}.jpg").write_bytes(buffer.getvalue())
            for i, text in enumerate(llm.replies):
                reply_name = f"reply_synthetic_cross_{name}_{args.model}-{args.effort}_pass{i}.txt"
                (fixtures / reply_name).write_text(text, encoding="utf-8")


if __name__ == "__main__":
    main()
