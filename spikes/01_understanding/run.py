"""Spike §7.1: extract POIs from one NDL Kyoto page with Claude via the `claude` CLI.

Throwaway (roadmap §7): answers "can the model find and place POIs accurately on these sheets,
and at what quota cost?" before stage 2 is built for real. Usage:

    uv run python spikes/01_understanding/run.py ndl:1118645:6 [--model sonnet] [--crop I ...]
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import io
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFont

from urbex_mapping.common.config import get_settings
from urbex_mapping.contracts.raw_map_asset import read_raw_assets

PROMPT_VERSION = "4"
CROP = 1024
OVERLAP = 160
SPIKE_DIR = Path(__file__).resolve().parent


def crop_boxes(width: int, height: int) -> list[tuple[int, int, int, int]]:
    def starts(total: int) -> list[int]:
        if total <= CROP:
            return [0]
        step = CROP - OVERLAP
        points = list(range(0, total - CROP, step))
        return [*points, total - CROP]

    return [(x, y, x + CROP, y + CROP) for y in starts(height) for x in starts(width)]


def with_grid(crop: Image.Image) -> Image.Image:
    """Faint labelled 100 px grid drawn over the crop itself.

    No margin: with one (v2) the models measured from the image corner, not the ruler's 0, and came
    out a margin-width off. Without one, image pixels are crop pixels whichever frame they use.
    """
    w, h = crop.size
    grid = Image.new("RGBA", crop.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(grid)
    font = ImageFont.load_default(size=13)
    for v in range(100, max(w, h), 100):
        if v < w:
            draw.line([(v, 0), (v, h)], fill=(255, 0, 0, 80))
            for y in range(50, h, 300):
                draw.text((v + 2, y), str(v), fill=(255, 0, 0, 200), font=font)
        if v < h:
            draw.line([(0, v), (w, v)], fill=(0, 0, 255, 80))
            for x in range(50, w, 300):
                draw.text((x, v + 2), str(v), fill=(0, 0, 255, 200), font=font)
    return Image.alpha_composite(crop.convert("RGBA"), grid).convert("RGB")


def ask_claude(png: bytes, prompt: str, model: str) -> dict[str, Any]:
    encoded = base64.b64encode(png).decode()
    message = {
        "type": "user",
        "message": {
            "role": "user",
            "content": [
                {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": encoded}},
                {"type": "text", "text": prompt},
            ],
        },
    }
    cmd = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    cmd += ["--model", model, "--restricted", "--disable-slash-commands"]
    # Neutral cwd so no project CLAUDE.md is picked up into the prompt.
    proc = subprocess.run(
        cmd, input=json.dumps(message) + "\n", capture_output=True, text=True, timeout=900, cwd=tempfile.gettempdir()
    )
    result = next((json.loads(line) for line in proc.stdout.splitlines() if '"type":"result"' in line), None)
    if result is None or result.get("is_error"):
        raise RuntimeError(f"claude failed (exit {proc.returncode}): {proc.stderr[:300]} {proc.stdout[-300:]}")
    return {"text": result["result"], "usage": result.get("usage", {}), "duration_ms": result.get("duration_ms")}


def parse_pois(text: str) -> list[dict[str, Any]]:
    body = text.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    parsed: dict[str, Any] = json.loads(body[body.index("{") : body.rindex("}") + 1])
    pois: list[dict[str, Any]] = parsed["pois"]
    return pois


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("source_ref")
    parser.add_argument("--model", default="sonnet")
    parser.add_argument("--crop", type=int, action="append", help="Only these crop indexes (repeatable).")
    args = parser.parse_args()

    settings = get_settings()
    asset = next(a for a in read_raw_assets(settings.raw_dir) if a.source_ref == args.source_ref)
    out_dir = settings.data_dir / "processed" / "understanding" / "spike01"
    cache_dir = out_dir / "cache"
    cache_dir.mkdir(parents=True, exist_ok=True)
    template = (SPIKE_DIR / "prompt.md").read_text(encoding="utf-8")

    page = Image.open(settings.raw_dir / asset.local_path)
    boxes = crop_boxes(*page.size)
    found: list[dict[str, Any]] = []
    for i, box in enumerate(boxes):
        if args.crop and i not in args.crop:
            continue
        crop = page.crop(box)
        buf = io.BytesIO()
        with_grid(crop).save(buf, "PNG")
        png = buf.getvalue()
        prompt = template.format(width=crop.width, height=crop.height)
        key = hashlib.sha256(png + prompt.encode() + args.model.encode() + PROMPT_VERSION.encode()).hexdigest()[:24]
        cached = cache_dir / f"{key}.json"
        if cached.exists():
            reply = json.loads(cached.read_text(encoding="utf-8"))
        else:
            reply = ask_claude(png, prompt, args.model)
            cached.write_text(json.dumps(reply, ensure_ascii=False), encoding="utf-8")
        pois = parse_pois(reply["text"])
        for poi in pois:
            # Crop-local -> full-page pixels (spec §0). Crops are sent at native scale, so only the offset applies.
            poi |= {"page_x": box[0] + int(poi["x"]), "page_y": box[1] + int(poi["y"]), "crop": i}
        found += pois
        print(f"crop {i + 1}/{len(boxes)} {box}: {len(pois)} POIs ({reply['duration_ms']} ms)")

    slug = asset.source_ref.replace(":", "_")
    result_json = json.dumps(found, ensure_ascii=False, indent=1)
    (out_dir / f"{slug}_{args.model}.json").write_text(result_json, encoding="utf-8")
    overlay = page.convert("RGB")
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default(size=22)
    for poi in found:
        x, y = poi["page_x"], poi["page_y"]
        draw.ellipse([x - 9, y - 9, x + 9, y + 9], outline="red", width=3)
        draw.text((x + 12, y - 12), f"{poi['category']}", fill="red", font=font)
    overlay.save(out_dir / f"{slug}_{args.model}_overlay.jpg", quality=85)
    print(f"{len(found)} POIs -> {out_dir}")


if __name__ == "__main__":
    main()
