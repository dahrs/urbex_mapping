from __future__ import annotations

import pytest

from tests.fakes import mvt_tile
from urbex_mapping.common.geo import tile_bounds
from urbex_mapping.common.mvt import decode, tile_lonlat


def test_decode_reads_each_wanted_layers_points_and_tags() -> None:
    tile = mvt_tile(
        {
            "symbol": [((0, 0), {"ftCode": 3232}), ((4096, 4096), {"ftCode": 3231})],
            "label": [((2048, 1024), {"knj": "東福寺", "annoCtg": 662})],
            "road": [((10, 10), {"ftCode": 2701})],
        }
    )

    features = decode(tile, 16, 57440, 25945, frozenset({"symbol", "label"}))

    assert [(f.layer, f.tags) for f in features] == [
        ("symbol", {"ftCode": 3232}),
        ("symbol", {"ftCode": 3231}),
        ("label", {"knj": "東福寺", "annoCtg": 662}),
    ]
    bounds = tile_bounds(57440, 25945, 16)
    assert features[0].lonlat == pytest.approx((bounds.west, bounds.north))  # tile pixel (0, 0): its NW corner
    assert features[1].lonlat == pytest.approx((bounds.east, bounds.south))
    assert features[2].lonlat == pytest.approx(tile_lonlat(16, 57440.5, 25945.25))


def test_decode_of_an_empty_tile_is_empty() -> None:
    assert decode(b"", 16, 0, 0, frozenset({"symbol"})) == []
