"""An independent accuracy check from the sheet's printed frame, when the catalogue gives its corners (spec §3).

Stanford's index map gives each sheet's frame corners in degrees (Tokyo datum); which pixels they are is
not known. The fit predicts them; the frame line is then looked for near each prediction:

- the thick printed border is the longest run of fully dark lines across the search window;
- the frame (neatline) is the line closest to it on the map side, 85–420 m in: map content sits inside
  it, the corner degrees and tick labels between it and the border.

Grey levels: one for the whole frame first (`DARK_LEVELS`, in turn); when none gives a frame, each edge takes
the first level of `EDGE_LEVELS` at which its line shows (2026-12-26): on 大阪近傍 1 the scanner's grey
background turns to ink at the level its light frame lines need (170), on 京都近傍 3 one frame line prints so light
it is only dark enough at 180. The shape checks below still judge the frame as a whole.

A line counts when it is dark along ~850 m of the edge, past the corner, within ±2 px across, once the
strip is sheared by the scan's lean (up to ~0.5°: 3–4 px over that length; the sharpest shear wins). Found corners must
make a frame with equal opposite sides (≤0.6 %; one wrong line, the border or a straight road, is off by
~1.7 %) and the catalogue frame's width/height (≤1.5 %). On 京都近傍 7 every corner came within ~8 px (~17 m) of the
hand-measured one, from predictions up to 600 m off.

The fit is then compared with the truth at any pixel (`frame_error_m`): its place in the frame by the
homography of the found corners, its true position by interpolating the catalogue corners. The check
summarises that over a 5 × 5 grid of the frame.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import numpy.typing as npt
from PIL import Image

from urbex_mapping.common.geo import CORNERS, Corner, frame_corners_wgs84
from urbex_mapping.common.projection import M_PER_DEG_LAT, LocalProjection
from urbex_mapping.contracts.georeferenced_map import FrameCheck
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent

log = logging.getLogger(__name__)

Affine = tuple[float, float, float, float, float, float]
# Grey levels below which a pixel is ink, tried in turn until a frame passes the shape check: thin frame
# lines print light grey on some scans (大阪近傍 7: none found below 128), and a level that catches them
# merges lines on others (none found at 165 on any pilot sheet).
DARK_LEVELS = (150, 140, 160, 130)
EDGE_LEVELS = (*DARK_LEVELS, 170, 180)
SEARCH_M = 600.0  # how far the fit may be off and the corner still be found
ALONG_M = 850.0
BORDER_REACH_M = 525.0  # past the search window, to find the border when the prediction falls inside the map
FRAME_FROM_BORDER_M = (85.0, 420.0)
THICK_M = 10.0
# The printed border is 9–13 px (~20–27 m) wide on the pilot scans; the scanner's grey margin past the paper's
# edge, dark at the lighter levels, is wider (54–133 px) and must not be taken for it.
MAX_THICK_M = 40.0
# The scan's lean is measured, not taken from the fit (京都近傍 7: the fit turns ~1°, the frame 0.15°):
# the sharpest of these shears, ±1.5 % in 0.25 % steps (≤0.5 px off over the sampled length).
LEANS = np.linspace(-0.015, 0.015, 13)
LEAN_PX = 2  # what the lean steps leave, plus the line's own width
FULL_LINE = 0.9  # share of the edge's length a line must darken
MAX_SIDE_MISMATCH = 0.006
# Width/height of the found frame vs the catalogue's: within 0.75 % on the 8 pilot sheets found (paper shrinks
# unevenly); a whole edge taken on the wrong line shifts it more.
MAX_ASPECT_MISMATCH = 0.015
GRID = 5
_UNIT_SQUARE = [(0.0, 0.0), (1.0, 0.0), (0.0, 1.0), (1.0, 1.0)]  # tl, tr, bl, br


def check_frame(image_path: Path, extent: CatalogueExtent, pixel_to_lonlat: Affine) -> FrameCheck | None:
    """The fit's error against the printed frame; None when the frame isn't found where the fit puts it."""
    truth = frame_corners_wgs84(extent)
    a, b, c, d, e, f = pixel_to_lonlat
    inverse = np.linalg.inv(np.array([[a, b], [d, e]]))
    predicted = {k: tuple(inverse @ np.array([lon - c, lat - f])) for k, (lon, lat) in truth.items()}
    projection = LocalProjection(*truth["tl"])
    m_per_px = math.sqrt(abs(a * e - b * d) * projection.m_per_deg_lon * M_PER_DEG_LAT)
    with Image.open(image_path) as image:
        grey = np.asarray(image.convert("L"))
    guesses = {k: (float(x), float(y)) for k, (x, y) in predicted.items()}
    width_m = math.dist(projection.to_m(*truth["tl"]), projection.to_m(*truth["tr"]))
    aspect = width_m / math.dist(projection.to_m(*truth["tl"]), projection.to_m(*truth["bl"]))
    for level in DARK_LEVELS:
        found = find_corners(grey < level, guesses, m_per_px, aspect)
        if found is not None:
            break
    else:
        masks = [grey < level for level in EDGE_LEVELS]
        found = find_corners(masks[0], guesses, m_per_px, aspect, fallbacks=masks[1:])
        if found is None:
            return None
        log.debug("frame found with a grey level per edge")
    return measure_against_frame(
        [(round(found[k][0], 1), round(found[k][1], 1)) for k in CORNERS], extent, pixel_to_lonlat
    )


def measure_against_frame(
    corners_px: list[tuple[float, float]], extent: CatalogueExtent, pixel_to_lonlat: Affine
) -> FrameCheck:
    """A fit's error against frame corners already found (tl, tr, bl, br), over a GRID × GRID grid of the frame."""
    to_px = _homography(_UNIT_SQUARE, corners_px)
    errors = [
        frame_error_m(corners_px, extent, pixel_to_lonlat, *_project(to_px, u, v))
        for u in np.linspace(0, 1, GRID)
        for v in np.linspace(0, 1, GRID)
    ]
    return FrameCheck(
        corners_px=corners_px,
        error_m_median=round(float(np.median(errors)), 1),
        error_m_max=round(max(errors), 1),
    )


def frame_error_m(
    corners_px: list[tuple[float, float]], extent: CatalogueExtent, pixel_to_lonlat: Affine, px: float, py: float
) -> float:
    """Distance between where the fit puts pixel (px, py) and where the printed frame says it is: its place
    in the frame (homography of the found corners) applied to the catalogue's corners."""
    truth = frame_corners_wgs84(extent)
    u, v = _project(_homography(corners_px, _UNIT_SQUARE), px, py)
    top = np.add(np.multiply(truth["tl"], 1 - u), np.multiply(truth["tr"], u))
    bottom = np.add(np.multiply(truth["bl"], 1 - u), np.multiply(truth["br"], u))
    true_lon, true_lat = np.add(top * (1 - v), bottom * v)
    a, b, c, d, e, f = pixel_to_lonlat
    projection = LocalProjection(*truth["tl"])
    fitted = projection.to_m(a * px + b * py + c, d * px + e * py + f)
    return math.dist(fitted, projection.to_m(float(true_lon), float(true_lat)))


def find_corners(
    dark: npt.NDArray[np.bool_],
    predicted: dict[Corner, tuple[float, float]],
    m_per_px: float,
    aspect: float | None = None,
    *,
    fallbacks: Sequence[npt.NDArray[np.bool_]] = (),
) -> dict[Corner, tuple[float, float]] | None:
    """The frame's corner pixels near the predicted ones, or None if any is missing or the frame is skewed;
    `aspect` = the frame's true width / height, checked when given. An edge whose line `dark` lacks is looked
    for in each of `fallbacks` (other grey levels) in turn."""
    search, along = SEARCH_M / m_per_px, ALONG_M / m_per_px
    height, width = dark.shape
    found: dict[Corner, tuple[float, float]] = {}
    for corner, (px, py) in predicted.items():
        if not (0 <= px < width and 0 <= py < height):
            log.debug("frame corner %s predicted outside the image at (%.0f, %.0f)", corner, px, py)
            return None
        inward_x = 1 if corner[1] == "l" else -1
        inward_y = 1 if corner[0] == "t" else -1
        rows = sorted((round(py + inward_y * search), round(py + inward_y * (search + along))))
        cols = sorted((round(px + inward_x * search), round(px + inward_x * (search + along))))
        masks = (dark, *fallbacks)
        x = next(
            (x for m in masks if (x := _frame_line(m, (py, rows), px, inward_x, search, m_per_px)) is not None), None
        )
        y = next(
            (y for m in masks if (y := _frame_line(m.T, (px, cols), py, inward_y, search, m_per_px)) is not None), None
        )
        if x is None or y is None:
            log.debug("frame corner %s not found near (%.0f, %.0f)", corner, px, py)
            return None
        found[corner] = (x, y)
    top, bottom = found["tr"][0] - found["tl"][0], found["br"][0] - found["bl"][0]
    left, right = found["bl"][1] - found["tl"][1], found["br"][1] - found["tr"][1]
    if min(top, bottom, left, right) <= 0:
        return None
    mismatch = max(abs(top - bottom) / top, abs(left - right) / left)
    if mismatch > MAX_SIDE_MISMATCH:
        log.debug("frame corners %s rejected: opposite sides differ by %.1f%%", found, 100 * mismatch)
        return None
    if aspect is not None and abs((top + bottom) / (left + right) / aspect - 1) > MAX_ASPECT_MISMATCH:
        log.debug("frame corners %s rejected: not the catalogue frame's shape", found)
        return None
    return found


def _frame_line(
    dark: npt.NDArray[np.bool_],
    along: tuple[float, list[int]],
    predicted: float,
    inward: int,
    search: float,
    m_per_px: float,
) -> float | None:
    """Position across the edge of the frame line at the corner. `dark` rows run along the edge (columns
    across it); `along` = (the corner's row, the row range sampled)."""
    corner_row, (first, last) = along
    rows = np.arange(max(first, 0), min(last, dark.shape[0]))
    reach = BORDER_REACH_M / m_per_px
    lo, hi = round(predicted - search - reach), round(predicted + search + reach)
    if len(rows) == 0 or hi - lo < 2:
        return None
    widest = MAX_THICK_M / m_per_px
    segment = max(
        (_sheared(dark, rows, corner_row, lo, hi, lean) for lean in LEANS), key=lambda s: _sharpness(s, widest)
    )
    leaning = segment.copy()
    for k in range(1, LEAN_PX + 1):
        leaning[:, k:] |= segment[:, :-k]
        leaning[:, :-k] |= segment[:, k:]
    plain = segment.mean(axis=0)
    thick = [r for r in _runs(plain >= FULL_LINE) if THICK_M <= len(r) * m_per_px <= MAX_THICK_M]
    if not thick:
        return None
    border = max(thick, key=len) + lo
    border_edge = border.max() if inward > 0 else border.min()
    nearest, farthest = (m / m_per_px for m in FRAME_FROM_BORDER_M)
    lines = [r + lo for r in _runs(leaning.mean(axis=0) >= FULL_LINE)]
    lines = [r for r in lines if nearest <= inward * (r.mean() - border_edge) <= farthest]
    if not lines:
        return None
    line = min(lines, key=lambda r: inward * r.mean())
    return float(line[np.argmax(plain[line - lo])])


def _sheared(
    dark: npt.NDArray[np.bool_], rows: npt.NDArray[np.intp], corner_row: float, lo: int, hi: int, lean: float
) -> npt.NDArray[np.bool_]:
    """Columns lo..hi of `rows`, each row shifted by `lean` per row from the corner, so a line leaning that
    much lands in one column (at its position at the corner)."""
    shift = np.round(lean * (rows - corner_row)).astype(np.intp)
    columns = np.arange(lo, hi)[None, :] + shift[:, None]
    inside = (columns >= 0) & (columns < dark.shape[1])
    sheared: npt.NDArray[np.bool_] = dark[rows[:, None], np.clip(columns, 0, dark.shape[1] - 1)] & inside
    return sheared


def _sharpness(segment: npt.NDArray[np.bool_], widest_px: float) -> float:
    """How dark the darkest columns are: highest when the lines run straight down the columns. A dark band wider
    than a border (a scan margin) is dark at any lean, so it is left out."""
    darkness = segment.mean(axis=0)
    for run in _runs(darkness >= FULL_LINE):
        if len(run) > widest_px:
            darkness[run] = 0
    return float(np.sort(darkness)[-16:].sum())


def _runs(mask: npt.NDArray[np.bool_]) -> list[npt.NDArray[np.intp]]:
    index = np.nonzero(mask)[0]
    if len(index) == 0:
        return []
    return list(np.split(index, np.nonzero(np.diff(index) > 1)[0] + 1))


def _homography(src: list[tuple[float, float]], dst: list[tuple[float, float]]) -> npt.NDArray[np.float64]:
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst, strict=True):
        rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        rhs += [u, v]
    solution = np.linalg.solve(np.array(rows, float), np.array(rhs, float))
    return np.append(solution, 1.0).reshape(3, 3)


def _project(h: npt.NDArray[np.float64], x: float, y: float) -> tuple[float, float]:
    u, v, w = h @ np.array([x, y, 1.0])
    return float(u / w), float(v / w)
