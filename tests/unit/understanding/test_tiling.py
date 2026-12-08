from __future__ import annotations

import pytest
from PIL import Image

from urbex_mapping.understanding.tiling import CROP_PX, OVERLAP_PX, Box, crop_boxes, draw_grid, pass_offset, to_page


def _covered(boxes: list[Box], width: int, height: int) -> bool:
    return all(
        any(left <= x < right and top <= y < bottom for left, top, right, bottom in boxes)
        for x in range(0, width, 7)
        for y in range(0, height, 7)
    )


@pytest.mark.parametrize("offset", [0, 432])
def test_crop_boxes_cover_whole_page_within_bounds(offset: int) -> None:
    boxes = crop_boxes(4094, 2807, offset_px=offset)
    assert all(0 <= left < right <= 4094 and 0 <= top < bottom <= 2807 for left, top, right, bottom in boxes)
    assert all(right - left <= CROP_PX and bottom - top <= CROP_PX for left, top, right, bottom in boxes)
    assert _covered(boxes, 4094, 2807)


def test_crop_boxes_small_page_is_one_crop() -> None:
    assert crop_boxes(800, 600) == [(0, 0, 800, 600)]


def test_crop_boxes_offset_moves_inner_crop_edges() -> None:
    first = {box[0] for box in crop_boxes(4094, 2807)}
    second = {box[0] for box in crop_boxes(4094, 2807, offset_px=pass_offset(1, 2))}
    assert first != second
    assert pass_offset(1, 2) == (CROP_PX - OVERLAP_PX) // 2


def test_to_page_adds_crop_offset() -> None:
    assert to_page((864, 1728, 1888, 2752), 10, 20) == (874, 1748)


def test_draw_grid_keeps_size_so_pixels_stay_crop_pixels() -> None:
    crop = Image.new("L", (1024, 700), 255)
    gridded = draw_grid(crop)
    assert gridded.size == crop.size
    assert gridded.getpixel((100, 5)) != (255, 255, 255)  # a grid line is drawn at x=100
    assert gridded.getpixel((150, 150)) == (255, 255, 255)
