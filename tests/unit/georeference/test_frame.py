from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest
from PIL import Image, ImageDraw

from urbex_mapping.common.geo import Corner, frame_corners_wgs84
from urbex_mapping.common.projection import M_PER_DEG_LAT, LocalProjection
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent
from urbex_mapping.georeference.frame import check_frame, find_corners, frame_error_m

M_PER_PX = 2.1
# A leaning frame (1 % across, as a parallelogram so an affine fits it exactly), 1000 × 800 px.
CORNERS: dict[Corner, tuple[float, float]] = {
    "tl": (300, 250),
    "tr": (1300, 260),
    "bl": (292, 1050),
    "br": (1292, 1060),
}
_LON_SPAN = 1000 * M_PER_PX / LocalProjection(135.0, 35.0).m_per_deg_lon
_LAT_SPAN = 800 * M_PER_PX / M_PER_DEG_LAT
EXTENT = CatalogueExtent(bounds_lonlat=(135.0, 35.0, 135.0 + _LON_SPAN, 35.0 + _LAT_SPAN), datum="wgs84")


def _sheet(road_x: int | None = 340) -> Image.Image:
    """Thick border 100 px outside the frame, a thin line just inside the border, the thin frame, and a long
    straight road 40 px inside the left edge (a line the detector must not take for the frame)."""
    image = Image.new("L", (1600, 1300), 215)
    draw = ImageDraw.Draw(image)

    def outline(offset: float, width: int) -> None:
        tl, tr, bl, br = (CORNERS[k] for k in ("tl", "tr", "bl", "br"))
        quad = [
            (tl[0] - offset, tl[1] - offset),
            (tr[0] + offset, tr[1] - offset),
            (br[0] + offset, br[1] + offset),
            (bl[0] - offset, bl[1] + offset),
        ]
        draw.line([*quad, quad[0]], fill=30, width=width)

    outline(100, 12)
    outline(85, 2)
    outline(0, 2)
    if road_x is not None:
        draw.line([(road_x, 300), (road_x - 8, 1000)], fill=40, width=2)
    return image


def _affine(shift_lon_m: float = 0.0) -> tuple[float, float, float, float, float, float]:
    """pixel → lon/lat mapping the frame's tl, tr, bl corners onto the extent's, shifted east."""
    truth = frame_corners_wgs84(EXTENT)
    src = np.array([[*CORNERS[k], 1.0] for k in ("tl", "tr", "bl")])
    lon = np.linalg.solve(src, [truth[k][0] for k in ("tl", "tr", "bl")])
    lat = np.linalg.solve(src, [truth[k][1] for k in ("tl", "tr", "bl")])
    lon[2] += shift_lon_m / LocalProjection(135.0, 35.0).m_per_deg_lon
    return (float(lon[0]), float(lon[1]), float(lon[2]), float(lat[0]), float(lat[1]), float(lat[2]))


def test_find_corners_finds_the_frame_not_the_border_or_a_road_from_guesses_far_off() -> None:
    dark = np.asarray(_sheet()) < 128
    guesses = {k: (x + 150, y - 120) for k, (x, y) in CORNERS.items()}

    found = find_corners(dark, guesses, M_PER_PX)

    assert found is not None
    for k, (x, y) in CORNERS.items():
        assert found[k] == pytest.approx((x, y), abs=3.5), k


def test_find_corners_none_when_one_edge_has_no_frame_line_near_a_corner() -> None:
    image = _sheet(road_x=None)
    # Wipe the left edge where the bottom-left corner samples it; the border's inner line is too close to count.
    ImageDraw.Draw(image).rectangle((280, 330, 298, 760), fill=215)
    assert find_corners(np.asarray(image) < 128, dict(CORNERS), M_PER_PX) is None


def test_find_corners_rejects_a_whole_edge_on_the_wrong_line_by_the_catalogue_shape() -> None:
    image = _sheet()
    ImageDraw.Draw(image).rectangle((280, 300, 298, 1040), fill=215)  # the left edge gone: both corners on the road
    dark = np.asarray(image) < 128
    assert find_corners(dark, dict(CORNERS), M_PER_PX) is not None  # equal opposite sides, but
    assert find_corners(dark, dict(CORNERS), M_PER_PX, aspect=1000 / 800) is None  # 960 px wide, not 1000


def test_find_corners_none_when_a_corner_is_predicted_outside_the_image() -> None:
    dark = np.asarray(_sheet()) < 128
    guesses = {**CORNERS, "tl": (-50.0, 250.0)}
    assert find_corners(dark, guesses, M_PER_PX) is None


def test_check_frame_measures_how_far_off_the_fit_is(tmp_path: Path) -> None:
    path = tmp_path / "sheet.png"
    _sheet().save(path)

    exact = check_frame(path, EXTENT, _affine())
    shifted = check_frame(path, EXTENT, _affine(shift_lon_m=120.0))

    assert exact is not None and shifted is not None
    assert exact.error_m_max < 10
    assert shifted.error_m_median == pytest.approx(120, abs=10)
    assert shifted.corners_px[0] == pytest.approx(CORNERS["tl"], abs=2.5)


def test_check_frame_finds_an_edge_whose_frame_line_prints_too_light_for_the_others_level(tmp_path: Path) -> None:
    image = _sheet(road_x=None)
    tl, bl = CORNERS["tl"], CORNERS["bl"]
    ImageDraw.Draw(image).line([tl, bl], fill=175, width=4)  # the left frame line: ink only below grey 180
    path = tmp_path / "sheet.png"
    image.save(path)

    found = check_frame(path, EXTENT, _affine())

    assert found is not None
    assert found.corners_px[2] == pytest.approx(CORNERS["bl"], abs=3.5)


def test_find_corners_takes_the_printed_border_not_a_wider_scan_margin_past_it() -> None:
    image = _sheet(road_x=None)
    ImageDraw.Draw(image).rectangle((0, 20, 1600, 110), fill=30)  # the scanner's margin above the paper, 90 px
    dark = np.asarray(image) < 128

    found = find_corners(dark, dict(CORNERS), M_PER_PX)

    assert found is not None
    assert found["tl"] == pytest.approx(CORNERS["tl"], abs=3.5)


def test_check_frame_none_without_a_frame_in_the_image(tmp_path: Path) -> None:
    path = tmp_path / "blank.png"
    Image.new("L", (1600, 1300), 215).save(path)
    assert check_frame(path, EXTENT, _affine()) is None


def test_frame_error_m_at_a_pixel_is_the_fit_shift() -> None:
    corners = [CORNERS[k] for k in ("tl", "tr", "bl", "br")]
    assert frame_error_m(corners, EXTENT, _affine(shift_lon_m=50.0), 800, 650) == pytest.approx(50, abs=1)
