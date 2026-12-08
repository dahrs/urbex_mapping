"""Cutting a page into model-sized crops and mapping answers back to page pixels (spec §0).

Crops are sent at native scale (1024 px, under the API's downscale threshold), so crop → page is a
pure offset. A labelled 100 px grid is drawn *on* the crop, with no margin: spike §7.1 found the
model reads positions to ~10–20 px against nearby lines, but measures from the image corner when
rulers sit in a margin, landing a margin-width off.
"""

from __future__ import annotations

from PIL import Image, ImageDraw, ImageFont

CROP_PX = 1024
OVERLAP_PX = 160
GRID_PX = 100

Box = tuple[int, int, int, int]


def crop_boxes(width: int, height: int, *, offset_px: int = 0) -> list[Box]:
    """(left, top, right, bottom) crops covering the whole page; `offset_px` shifts the inner grid."""
    return [
        (x, y, min(x + CROP_PX, width), min(y + CROP_PX, height))
        for y in _starts(height, offset_px)
        for x in _starts(width, offset_px)
    ]


def pass_offset(pass_index: int, passes: int) -> int:
    """Each pass shifts the grid by an equal share of the step, so a POI cut by one crop edge isn't by the next."""
    return (pass_index * (CROP_PX - OVERLAP_PX)) // passes


def _starts(total: int, offset_px: int) -> list[int]:
    if total <= CROP_PX:
        return [0]
    step = CROP_PX - OVERLAP_PX
    # 0 and the last full crop are always included so every pixel is covered in every pass.
    return sorted({0, *range(offset_px, total - CROP_PX, step), total - CROP_PX})


def to_page(box: Box, x: int, y: int) -> tuple[int, int]:
    return box[0] + x, box[1] + y


def draw_grid(crop: Image.Image) -> Image.Image:
    """Faint grid: red vertical lines labelled with x, blue horizontal lines labelled with y."""
    width, height = crop.size
    overlay = Image.new("RGBA", crop.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    font = ImageFont.load_default(size=13)
    for v in range(GRID_PX, max(width, height), GRID_PX):
        if v < width:
            draw.line([(v, 0), (v, height)], fill=(255, 0, 0, 80))
            for y in range(50, height, 300):
                draw.text((v + 2, y), str(v), fill=(255, 0, 0, 200), font=font)
        if v < height:
            draw.line([(0, v), (width, v)], fill=(0, 0, 255, 80))
            for x in range(50, width, 300):
                draw.text((x, v + 2), str(v), fill=(0, 0, 255, 200), font=font)
    return Image.alpha_composite(crop.convert("RGBA"), overlay).convert("RGB")
