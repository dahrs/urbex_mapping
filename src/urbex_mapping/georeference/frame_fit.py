"""A sheet fitted from its printed frame, the names only placing it (spec §3, amended 2026-12-26).

The four frame corners found in the image (`frame.check_frame`) and the catalogue's corners in degrees fix the
sheet's scale, rotation and shape: an affine through them is within 2–9 m of the corners on the 8 Kyoto-area
sheets where the frame was found. Only its position is then taken from the names: features lie a consistent
~40 m south of where the frame alone puts them (all 8 sheets, symbols as much as labels, so not label offset;
the catalogue corners' or stage 2's positions, unresolved). How far depends on the reference (spike 12):
survey points 1 m, GSI temple/shrine symbols 14–20 m, names 44 m. With no shift at all stage 4 found fewer
matches (missing 534 → 555), so the names' shift is kept. The shift is the median, over the accepted names,
of feature minus frame position; a name is accepted when its nearest candidate lies within `INLIER_M` of the
shifted frame, re-chosen twice like the names fit's refits.

QA (spec §3): each name's leave-one-out error is its distance from the shift of the others: LOO median 54–118 m
against 78–148 m for the names fit on the same sheets. Checked on the 179 POIs a name or height matched: median
distance to their feature 65 m against 85 m for the names fit (closer 58 % of the time; triangulation points
58 vs 78 m). The error no longer grows away from the anchors, so every POI gets one radius from the names'
LOO p90 (`georeference.FRAME_RADIUS_FACTOR`). Its tail is where stage 2 puts a place, not the fit: covering as
many survivors as before takes as large a radius as before (~270 m median).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from urbex_mapping.common.geo import CORNERS, frame_corners_wgs84
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent
from urbex_mapping.georeference.anchors import Place
from urbex_mapping.georeference.fit import INLIER_M, Anchor, Matrix, affine, apply, inliers

REFITS = 2


@dataclass(frozen=True)
class FrameFit:
    matrix: Matrix  # pixel → local metres, like `fit.Fit`
    shift_m: tuple[float, float]  # east, north: the names' median offset from the frame
    anchors: tuple[Anchor, ...]
    anchor_errors_m: list[float]  # leave-one-out, per anchor
    corners_px: list[tuple[float, float]]  # tl, tr, bl, br
    corner_lonlat: list[tuple[float, float]]
    corner_errors_m: list[float]  # each corner from the affine through the other three


def fit_frame(
    corners_px: list[tuple[float, float]],
    extent: CatalogueExtent,
    seeds: tuple[Anchor, ...],
    places: list[Place],
    projection: LocalProjection,
    *,
    inlier_m: float = INLIER_M,
) -> FrameFit | None:
    """The frame's affine, shifted onto the names; `seeds`: the names fit's anchors, for the first shift.
    None when fewer than two names agree with the frame (no leave-one-out without them)."""
    truth = frame_corners_wgs84(extent)
    corner_lonlat = [truth[k] for k in CORNERS]
    src = np.array(corners_px, dtype=np.float64)
    dst = np.array([projection.to_m(*ll) for ll in corner_lonlat], dtype=np.float64)
    frame = affine(src, dst)
    corner_errors = [
        math.dist(apply(affine(np.delete(src, i, 0), np.delete(dst, i, 0)), *src[i]), tuple(dst[i]))
        for i in range(len(src))
    ]
    anchors = seeds
    matrix = frame
    for _ in range(REFITS + 1):
        if len(anchors) < 2:
            return None
        shift = np.median(_offsets(frame, anchors), axis=0)
        matrix = frame + np.array([[0, 0, shift[0]], [0, 0, shift[1]]])
        anchors = tuple(inliers(matrix, places, inlier_m))
    if len(anchors) < 2:
        return None
    offsets = _offsets(frame, anchors)
    shift = np.median(offsets, axis=0)
    matrix = frame + np.array([[0, 0, shift[0]], [0, 0, shift[1]]])
    errors = [
        float(np.linalg.norm(offsets[i] - np.median(np.delete(offsets, i, 0), axis=0))) for i in range(len(offsets))
    ]
    return FrameFit(
        matrix=matrix,
        shift_m=(float(shift[0]), float(shift[1])),
        anchors=anchors,
        anchor_errors_m=errors,
        corners_px=corners_px,
        corner_lonlat=corner_lonlat,
        corner_errors_m=corner_errors,
    )


def _offsets(frame: Matrix, anchors: tuple[Anchor, ...]) -> npt.NDArray[np.float64]:
    """Per anchor, its feature minus where the frame puts it, in metres (east, north)."""
    rows = [np.subtract((a.candidate.x_m, a.candidate.y_m), apply(frame, *a.place.poi.pixel_xy)) for a in anchors]
    return np.array(rows, dtype=np.float64).reshape(-1, 2)
