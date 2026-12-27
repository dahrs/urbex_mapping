from __future__ import annotations

import numpy as np
import pytest

from tests.fakes import sheet_lonlat, synthetic_sheet
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent
from urbex_mapping.georeference.anchors import Place, find_candidates
from urbex_mapping.georeference.fit import Anchor, apply, ransac
from urbex_mapping.georeference.frame_fit import fit_frame

CORNERS_PX = [(0.0, 0.0), (5000.0, 0.0), (0.0, 4000.0), (5000.0, 4000.0)]
PROJECTION = LocalProjection(135.8, 35.0)


def _extent(east_m: float = 0.0, north_m: float = 0.0) -> CatalogueExtent:
    west, north = sheet_lonlat(0, 0)
    east, south = sheet_lonlat(5000, 4000)
    dlon, dlat = east_m / PROJECTION.m_per_deg_lon, north_m / 110_574
    return CatalogueExtent(bounds_lonlat=(west + dlon, south + dlat, east + dlon, north + dlat), datum="wgs84")


def _places_and_seeds() -> tuple[list[Place], tuple[Anchor, ...]]:
    pois, features = synthetic_sheet()
    places = find_candidates(pois, features, PROJECTION)
    fit = ransac(places)
    assert fit is not None
    return places, fit.anchors


def test_fit_frame_takes_shape_from_the_corners_and_position_from_the_names() -> None:
    places, seeds = _places_and_seeds()

    framed = fit_frame(CORNERS_PX, _extent(east_m=-40, north_m=45), seeds, places, PROJECTION)

    assert framed is not None
    assert framed.shift_m == pytest.approx((40, -45), abs=25)  # the names undo the catalogue's offset
    assert max(framed.corner_errors_m) < 1  # a true rectangle: each corner from the other three
    truth = PROJECTION.to_m(*sheet_lonlat(2500, 2000))
    assert np.hypot(*np.subtract(apply(framed.matrix, 2500, 2000), truth)) < 30
    assert len(framed.anchor_errors_m) == len(framed.anchors) >= 8


def test_fit_frame_needs_at_least_two_names() -> None:
    places, seeds = _places_and_seeds()

    assert fit_frame(CORNERS_PX, _extent(), seeds[:1], places, PROJECTION) is None
