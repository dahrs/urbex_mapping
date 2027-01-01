"""Spike 14: does a blind symbol check on a tight crop drop stage 2's misreads and keep the real losses?

For each of spike 13's 40 reviewed places, the stage 2 model is shown the old sheet around stage 2's point
with a red ring, beside lettered legend examples from these sheets (spike 13's `legend.py`). It lists the
symbols it sees inside the ring, without being told what stage 2 read. A place is kept when one of them is
the kind stage 2 gave it. Scored against spike 13's verdicts: gone or still there = real, misread = not.
Replies are cached under data/raw/cache/spike14/.

    uv run python spikes/14_symbol_check/run.py [review|repeat|control|symbol-control]

`repeat` asks the review places again, uncached. `control` checks 30 places stage 4 matched by name to a
modern place of their kind; `symbol-control` 30 with no printed name, matched by kind close in: how often
the check drops a correct reading.
"""

from __future__ import annotations

import collections
import json
import math
import random
import sys
from pathlib import Path
from typing import NamedTuple

from PIL import Image, ImageDraw, ImageFont
from pydantic import BaseModel

from urbex_mapping.common.claude_cli import ClaudeCli, parse_json_object
from urbex_mapping.common.config import Settings, get_settings
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.map_diff import MapDiff
from urbex_mapping.contracts.raw_map_asset import RawMapAsset, read_raw_assets
from urbex_mapping.understanding.extract import ResponseCache, png_bytes

HERE = Path(__file__).parent
PROMPT = (HERE / "prompt.md").read_text("utf-8")
VERDICTS = HERE.parent / "13_missing_review" / "verdicts.jsonl"
WINDOW_PX = 200  # sheet pixels, ~420 m
ZOOM = 2
RING_PX = 75  # sheet pixels, ~160 m radius
TILE = 130
RED = (220, 40, 30)
CONTROL_N = 30
CONTROL_SEED = 14

# Stage 2's icon class → the legend letters that confirm it.
LETTERS = {
    "shrine": {"A"},
    "temple": {"B"},
    "school": {"C"},
    "government": {"D", "L"},
    "post_office": {"E"},
    "hospital": {"F"},
    "factory": {"G"},
    "mountain": {"H", "I"},
    "cemetery": {"J"},
    "tomb": {"J"},
    "police": {"K"},
}


class Case(NamedTuple):
    key: str
    ref: str
    poi_id: str
    verdict: str
    real: bool


class Seen(BaseModel):
    letter: str
    seen: str


class Reply(BaseModel):
    symbols: list[Seen]
    note: str = ""


def legend_panel(page_dir: Path) -> Image.Image:
    legend = json.loads((page_dir / "legend.json").read_text("utf-8"))["old"]
    panel = Image.new("RGB", (3 * TILE, 3 * TILE), "white")
    draw = ImageDraw.Draw(panel)
    font = ImageFont.load_default(size=22)
    for n, entry in enumerate(legend):
        with Image.open(page_dir / entry["img"]) as tile:
            x, y = (n % 3) * TILE, (n // 3) * TILE
            panel.paste(tile.convert("RGB").resize((TILE - 6, TILE - 6)), (x + 3, y + 3))
        draw.rectangle((x + 3, y + 3, x + 30, y + 30), fill="white")
        draw.text((x + 8, y + 4), "ABCDEFGHI"[n], fill=RED, font=font)
    return panel


def view(page: Image.Image, xy: tuple[int, int], panel: Image.Image) -> Image.Image:
    half = WINDOW_PX // 2
    x, y = xy
    side = WINDOW_PX * ZOOM
    crop = page.crop((x - half, y - half, x + half, y + half)).convert("RGB").resize((side, side))
    c, r = side / 2, RING_PX * ZOOM
    ImageDraw.Draw(crop).ellipse((c - r, c - r, c + r, c + r), outline=RED, width=3)
    out = Image.new("RGB", (side + 20 + panel.width, max(side, panel.height)), "white")
    out.paste(crop, (0, 0))
    out.paste(panel, (side + 20, 0))
    return out


def review_cases(page_dir: Path) -> list[Case]:
    """Spike 13's 40 reviewed places: gone or still there = real, misread = not."""
    items = {i["key"]: i for i in json.loads((page_dir / "items.json").read_text("utf-8"))}
    cases = []
    for line in VERDICTS.read_text("utf-8").splitlines():
        if line.strip():
            v = json.loads(line)
            ref, poi_id = items[v["id"]]["ref"].split("|")
            cases.append(Case(v["id"], ref, poi_id, v["data"]["verdict"], v["data"]["verdict"] in ("gone", "there")))
    return cases


def control_cases(st: Settings, assets: dict[str, RawMapAsset], page_dir: Path) -> list[Case]:
    """Places stage 4 matched by name to a modern place of their kind: the symbol is almost surely there."""
    legend = {e["poi_id"] for e in json.loads((page_dir / "legend.json").read_text("utf-8"))["old"]}
    pool = []
    for asset in assets.values():
        path = st.processed_dir / "diff" / f"{asset.content_hash}.json"
        if not path.exists():
            continue
        for entry in MapDiff.model_validate_json(path.read_text("utf-8")).entries:
            kind = entry.icon_class
            if entry.match_kind == "name" and entry.poi_id and kind in LETTERS and kind != "mountain":
                if entry.poi_id not in legend:
                    pool.append(Case(f"c{len(pool):03d}", asset.source_ref, entry.poi_id, "name match", True))
    picked = random.Random(CONTROL_SEED).sample(pool, min(CONTROL_N, len(pool)))
    return [Case(f"c{n:02d}", c.ref, c.poi_id, c.verdict, c.real) for n, c in enumerate(picked, 1)]


def symbol_control_cases(st: Settings, assets: dict[str, RawMapAsset], page_dir: Path) -> list[Case]:
    """Places with no printed name matched by kind in the inner quarter of their radius (~4 % chance, spike
    13's predecessor study): real symbol-only readings, the only ones the check decides."""
    legend = {e["poi_id"] for e in json.loads((page_dir / "legend.json").read_text("utf-8"))["old"]}
    pool = []
    for asset in assets.values():
        path = st.processed_dir / "diff" / f"{asset.content_hash}.json"
        if not path.exists():
            continue
        for entry in MapDiff.model_validate_json(path.read_text("utf-8")).entries:
            kind, match, radius = entry.icon_class, entry.match, entry.uncertainty_radius_m
            if entry.match_kind != "kind" or match is None or radius is None or entry.poi_id in legend:
                continue
            if kind in LETTERS and kind != "mountain" and not entry.label and match.distance_m <= radius / 4:
                pool.append(Case("", asset.source_ref, entry.poi_id or "", "close kind match", True))
    picked = random.Random(CONTROL_SEED).sample(pool, min(CONTROL_N, len(pool)))
    return [Case(f"s{n:02d}", c.ref, c.poi_id, c.verdict, c.real) for n, c in enumerate(picked, 1)]


def main(mode: str) -> None:
    st = get_settings()
    page_dir = st.raw_dir / "cache" / "spike13" / "page"
    assets = {a.source_ref: a for a in read_raw_assets(st.raw_dir)}
    builders = {"control": control_cases, "symbol-control": symbol_control_cases}
    cases = builders[mode](st, assets, page_dir) if mode in builders else review_cases(page_dir)
    panel = legend_panel(page_dir)
    llm = ClaudeCli(st.llm_model, effort=st.llm_effort, timeout_s=st.llm_timeout_s)
    # A second cache for the repeat, so the same prompts are asked afresh: run-to-run noise.
    cache = ResponseCache(st.raw_dir / "cache" / ("spike14-repeat" if mode == "repeat" else "spike14"))
    out_dir = st.raw_dir / "cache" / "spike14" / "views"
    out_dir.mkdir(parents=True, exist_ok=True)
    pages: dict[str, Image.Image] = {}
    rows = []
    for case in cases:
        asset = assets[case.ref]
        h = asset.content_hash
        ann = MapAnnotation.model_validate_json((st.processed_dir / "understanding" / f"{h}.json").read_text())
        poi = next(p for p in ann.pois if p.poi_id == case.poi_id)
        geo = GeoreferencedMap.model_validate_json((st.processed_dir / "georeference" / f"{h}.json").read_text())
        assert geo.pixel_to_lonlat is not None
        a, b, c, d, e, f = geo.pixel_to_lonlat
        lat = d * poi.pixel_xy[0] + e * poi.pixel_xy[1] + f
        m_per_px = math.sqrt(abs(a * e - b * d) * 111_320**2 * math.cos(math.radians(lat)))
        if h not in pages:
            with Image.open(st.raw_dir / asset.local_path) as image:
                pages[h] = image.convert("RGB")
        image = view(pages[h], poi.pixel_xy, panel)
        image.save(out_dir / f"{case.key}.png")
        prompt = PROMPT.format(size=WINDOW_PX * ZOOM, zoom=ZOOM, ring_m=round(2 * RING_PX * m_per_px, -1))
        reply = cache.get_or_ask(llm, prompt, png_bytes(image), lambda t: Reply.model_validate(parse_json_object(t)))
        letters = {s.letter for s in reply.symbols}
        wanted = LETTERS.get(poi.icon_class)
        keep = None if wanted is None else bool(letters & wanted)
        rows.append(
            {
                "key": case.key,
                "kind": poi.icon_class,
                "verdict": case.verdict,
                "real": case.real,
                "keep": keep,
                "seen": [f"{s.letter}: {s.seen}" for s in reply.symbols],
            }
        )
        print(json.dumps(rows[-1], ensure_ascii=False), flush=True)
    (HERE / f"results-{mode}.json").write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", "utf-8")
    report(rows)


def report(rows: list[dict[str, object]]) -> None:
    table = collections.Counter((r["real"], r["keep"]) for r in rows)
    print("\n            kept  dropped  not checkable")
    for real, name in ((True, "real"), (False, "misread")):
        print(f"{name:<10} {table[(real, True)]:>5} {table[(real, False)]:>8} {table[(real, None)]:>14}")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "review")
