from __future__ import annotations

from pathlib import Path

import pytest

from tests.fakes import FakeFetcher, mvt_tile
from urbex_mapping.common.geo import BBox, tile_bounds
from urbex_mapping.common.gsi import TILE_URL, ZOOM, GsiGazetteer

X, Y = 57440, 25945
TILE = tile_bounds(X, Y, ZOOM)
INSIDE = BBox(TILE.west + 1e-6, TILE.south + 1e-6, TILE.east - 1e-6, TILE.north - 1e-6)


def _url(x: int = X, y: int = Y) -> str:
    return TILE_URL.format(z=ZOOM, x=x, y=y)


def _fetcher() -> FakeFetcher:
    fetcher = FakeFetcher()
    tile = mvt_tile(
        {
            "symbol": [
                ((1000, 1000), {"ftCode": 3232}),  # temple
                ((2000, 2000), {"ftCode": 6311}),  # a rice field: not a kind stage 4 compares
                ((3000, 3000), {"ftCode": 3231}),  # shrine
                ((3100, 3000), {"ftCode": 7102, "alti": 452}),  # triangulation point
            ],
            "label": [
                ((1100, 1000), {"knj": "東福寺", "annoCtg": 662}),
                ((1200, 1000), {"knj": "某町", "annoCtg": 210}),  # an area name
                ((1300, 1000), {"knj": "行者山", "annoCtg": 312}),
                ((1300, 1000), {"knj": "行者山", "annoCtg": 810}),  # the same name again, without kana
            ],
            "elevation": [((1400, 1400), {"ftCode": 7201, "alti": 230})],
        }
    )
    fetcher.add(_url(), tile)
    return fetcher


def test_gsi_gazetteer_gives_symbols_names_and_surveyed_heights_of_compared_kinds(tmp_path: Path) -> None:
    features = GsiGazetteer(_fetcher(), tmp_path).features(INSIDE)

    assert [(f.kinds, f.name, f.height_m) for f in features] == [
        (("temple",), None, None),
        (("shrine",), None, None),
        (("survey_point",), None, 452.0),
        (("temple",), "東福寺", None),
        (("peak",), "行者山", None),
        (("survey_point",), None, 230.0),
    ]
    assert all(f.ref.startswith("gsi:") for f in features)
    assert all(INSIDE.west <= f.lonlat[0] <= INSIDE.east for f in features)


def test_gsi_gazetteer_fetches_each_tile_once_and_caches_a_404_as_no_data(tmp_path: Path) -> None:
    fetcher = _fetcher()
    two_tiles = BBox(INSIDE.west, INSIDE.south, INSIDE.east + (TILE.east - TILE.west) / 2, INSIDE.north)

    first = GsiGazetteer(fetcher, tmp_path).features(two_tiles)
    second = GsiGazetteer(fetcher, tmp_path).features(two_tiles)

    assert fetcher.requested == [_url(), _url(X + 1)]  # the second tile is a 404, also cached
    assert first == second and len(first) == 6


def test_gsi_gazetteer_raises_on_a_server_error_and_caches_nothing(tmp_path: Path) -> None:
    fetcher = FakeFetcher()
    fetcher.add(_url(), b"busy", status=503)
    with pytest.raises(ConnectionError):
        GsiGazetteer(fetcher, tmp_path).features(INSIDE)
    assert not list(tmp_path.rglob("*.pbf"))
