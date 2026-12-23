from __future__ import annotations

import numpy as np
import pytest

from tests.fakes import KYOTO_LONLAT
from urbex_mapping.common.geo import (
    BBox,
    flip_tile_row,
    frame_corners_wgs84,
    lonlat_to_tile,
    tile_bounds,
    tiles_covering,
    tokyo_to_wgs84,
)
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent


def test_bbox_rejects_inverted_corners() -> None:
    with pytest.raises(ValueError):
        BBox(west=136.0, south=35.0, east=135.0, north=36.0)


def test_bbox_parse_reads_west_south_east_north() -> None:
    assert BBox.parse("135.7,34.9,135.8,35.1") == BBox(135.7, 34.9, 135.8, 35.1)


def test_bbox_parse_rejects_wrong_arity() -> None:
    with pytest.raises(ValueError):
        BBox.parse("135.7,34.9,135.8")


def test_bbox_intersects_overlapping_but_not_edge_touching() -> None:
    box = BBox(0, 0, 10, 10)
    assert box.intersects(BBox(5, 5, 15, 15))
    assert not box.intersects(BBox(10, 0, 20, 10))


def test_lonlat_to_tile_matches_known_kyoto_tile() -> None:
    assert lonlat_to_tile(*KYOTO_LONLAT, 16) == (57483, 25956)


def test_tile_bounds_contains_the_point_it_came_from() -> None:
    lon, lat = KYOTO_LONLAT
    bounds = tile_bounds(*lonlat_to_tile(lon, lat, 12), 12)
    assert bounds.west <= lon < bounds.east
    assert bounds.south <= lat < bounds.north


def test_tiles_covering_spans_all_tiles_of_the_bbox() -> None:
    bounds = tile_bounds(100, 200, 10)
    inner = BBox(bounds.west + 1e-6, bounds.south + 1e-6, bounds.east - 1e-6, bounds.north - 1e-6)
    assert list(tiles_covering(inner, 10)) == [(100, 200)]
    assert len(list(tiles_covering(inner, 11))) == 4


def test_flip_tile_row_is_its_own_inverse() -> None:
    assert flip_tile_row(25956, 16) == 39579
    assert flip_tile_row(flip_tile_row(25956, 16), 16) == 25956


def test_frame_corners_wgs84_shifts_tokyo_datum_corners_by_about_400_m() -> None:
    tokyo = CatalogueExtent(bounds_lonlat=(135.75, 34.92, 135.88, 35.0), datum="tokyo")
    corners = frame_corners_wgs84(tokyo)
    projection = LocalProjection(135.75, 35.0)
    shift = np.subtract(projection.to_m(*corners["tl"]), projection.to_m(135.75, 35.0))
    assert 350 < float(np.hypot(*shift)) < 550


def test_frame_corners_wgs84_leaves_wgs84_corners_alone() -> None:
    extent = CatalogueExtent(bounds_lonlat=(135.0, 34.0, 135.1, 34.1), datum="wgs84")
    assert frame_corners_wgs84(extent) == {
        "tl": (135.0, 34.1),
        "tr": (135.1, 34.1),
        "bl": (135.0, 34.0),
        "br": (135.1, 34.0),
    }


def test_tokyo_to_wgs84_matches_the_printed_kyoto_frame_shift() -> None:
    lon, lat = tokyo_to_wgs84(135.75, 35.0)
    assert (lon, lat) == pytest.approx((135.74716, 35.00324), abs=2e-5)  # ~260 m west, ~360 m north
