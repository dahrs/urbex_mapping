"""Spike 08, part 2: data for the review page — the sheet, every place's status, a crop per candidate.

Reads candidates.py's lost_candidates.json and writes <out>/sheet.jpg and <out>/places.json.

    uv run python -u spikes/08_lost_candidates/build_page.py <out dir>
"""

from __future__ import annotations

import base64
import io
import json
import sys
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from urbex_mapping.common.config import get_settings  # noqa: E402

OUT = get_settings().processed_dir / "understanding" / "spike07"
SHEET_PX = 1800  # page copy width
CROP_PX = 280  # half-scan pixels around a candidate (~590 m at 2.1 m/px)
CROP_OUT = 220


def _crop(page: Image.Image, x: int, y: int) -> str:
    half = CROP_PX // 2
    crop = page.crop((x - half, y - half, x + half, y + half)).resize((CROP_OUT, CROP_OUT), Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(crop)
    r = 16
    c = CROP_OUT // 2
    draw.ellipse((c - r, c - r, c + r, c + r), outline=(200, 30, 30), width=3)
    buffer = io.BytesIO()
    crop.save(buffer, "JPEG", quality=78)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def main() -> None:
    out = Path(sys.argv[1])
    out.mkdir(parents=True, exist_ok=True)
    data = json.loads((OUT / "lost_candidates.json").read_text("utf-8"))
    with Image.open(OUT / "stf_xk687yp0207_7320.jpg") as image:
        page = image.convert("RGB")
    small = page.resize((SHEET_PX, round(page.height * SHEET_PX / page.width)), Image.Resampling.LANCZOS)
    small.save(out / "sheet.jpg", "JPEG", quality=72)
    rows = []
    for r in data["rows"]:
        row = {
            k: r.get(k)
            for k in (
                "poi_id", "label", "icon_class", "group", "description", "review", "lat", "lon", "status",
                "priority", "osm_match", "nearest_same_kind_m", "nearest_same_kind", "pixel_xy",
            )
        }  # fmt: skip
        if r["status"] == "missing":
            row["crop"] = _crop(page, *r["pixel_xy"])
        rows.append(row)
    payload = {"radius_m": round(data["radius_m"]), "size": list(page.size), "rows": rows}
    (out / "places.json").write_text(json.dumps(payload, ensure_ascii=False), "utf-8")
    print(f"{len(rows)} places, {sum(r['status'] == 'missing' for r in rows)} with crops -> {out}")


if __name__ == "__main__":
    main()
