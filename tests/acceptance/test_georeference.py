"""Stage 3 end to end on a real sheet: Stanford's 京都東南部 1:25,000, from its own names (spec §3, §6; spike 07).

Fixture (`data/fixtures/georeference/stanford_xk687yp0207/`, built by `record_georeference_fixture.py`):
stage 2's real annotation of the half-size scan (opus/medium + judge), the OpenStreetMap features its names
could match (© OpenStreetMap contributors, ODbL), and the printed frame. Truth is the printed corner
coordinates through a 4-corner homography and the usual Tokyo-datum → WGS84 approximation; the fit never
sees it. Spike 07 got 68 m median / 158 m max; the bars leave room for small code changes, not regressions.
"""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import numpy.typing as npt

from tests.fakes import FIXTURES, FakeGazetteer
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.osm import OsmFeature
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.georeference.georeference import Georeferencer
from urbex_mapping.georeference.projection import LocalProjection

_DIR = FIXTURES / "georeference" / "stanford_xk687yp0207"
_REGION = BBox(135.60, 34.80, 136.00, 35.15)  # "around Kyoto": no corner coordinates used
_MAX_MEDIAN_M = 90
_MAX_ERROR_M = 200
_MIN_ANCHORS = 25


def _homography(src: list[list[float]], dst: list[tuple[float, float]]) -> npt.NDArray[np.float64]:
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst, strict=True):
        rows += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        rhs += [u, v]
    return np.append(np.linalg.solve(np.array(rows, float), np.array(rhs, float)), 1.0).reshape(3, 3)


def _truth(frame: dict[str, Any]) -> tuple[npt.NDArray[np.float64], npt.NDArray[np.float64]]:
    """(annotation px → Tokyo lon/lat, its inverse)."""
    lon = {"tl": frame["lon_w"], "bl": frame["lon_w"], "tr": frame["lon_e"], "br": frame["lon_e"]}
    lat = {"tl": frame["lat_n"], "tr": frame["lat_n"], "bl": frame["lat_s"], "br": frame["lat_s"]}
    keys = ("tl", "tr", "bl", "br")
    s = frame["scale_to_annotation"]
    h = _homography([[c * s for c in frame["corners_px"][k]] for k in keys], [(lon[k], lat[k]) for k in keys])
    return h, np.linalg.inv(h)


def _project(h: npt.NDArray[np.float64], x: float, y: float) -> tuple[float, float]:
    u, v, w = h @ np.array([x, y, 1.0])
    return float(u / w), float(v / w)


def _tokyo_to_wgs84(lon: float, lat: float) -> tuple[float, float]:
    return (
        lon - 0.000046038 * lat - 0.000083043 * lon + 0.01004,
        lat - 0.00010695 * lat + 0.000017464 * lon + 0.0046017,
    )


def _asset(annotation: MapAnnotation) -> RawMapAsset:
    return RawMapAsset(
        source="stanford",
        source_ref=annotation.source_ref,
        source_item_id="stanford:xk687yp0207",
        page_index=None,
        title="二万五千分一地形圖 京都東南部",
        edition_year=1922,
        source_url="https://purl.stanford.edu/xk687yp0207",
        license_note="public domain",
        georeference=None,
        local_path=Path("images/x.jpg"),
        content_hash=annotation.asset_content_hash,
        mime_type="image/jpeg",
        width=7320,
        height=5609,
        retrieved_at=datetime(2026, 12, 17, tzinfo=UTC),
        stage_version="retrieval/stanford@1",
    )


def test_a_real_sheet_georeferences_itself_from_its_names() -> None:
    annotation = MapAnnotation.model_validate_json((_DIR / "annotation.json").read_text("utf-8"))
    features = [OsmFeature.model_validate(f) for f in json.loads((_DIR / "osm_features.json").read_text("utf-8"))]
    frame = json.loads((_DIR / "frame.json").read_text("utf-8"))

    result = Georeferencer(FakeGazetteer(features)).georeference(annotation, "fixture", _asset(annotation), _REGION)

    assert result.quality == "ok", result.quality_reasons
    assert len(result.control_points) >= _MIN_ANCHORS
    assert result.pixel_to_lonlat is not None
    a, b, c, d, e, f = result.pixel_to_lonlat
    to_tokyo, to_px = _truth(frame)
    metres = LocalProjection(135.81, 34.958)
    errors = []
    for gx in np.linspace(0.02, 0.98, 25):
        for gy in np.linspace(0.02, 0.98, 25):
            tokyo = (
                frame["lon_w"] + gx * (frame["lon_e"] - frame["lon_w"]),
                frame["lat_n"] + gy * (frame["lat_s"] - frame["lat_n"]),
            )
            px, py = _project(to_px, *tokyo)
            true = _tokyo_to_wgs84(*_project(to_tokyo, px, py))
            fitted = (a * px + b * py + c, d * px + e * py + f)
            errors.append(math.dist(metres.to_m(*fitted), metres.to_m(*true)))
    assert float(np.median(errors)) <= _MAX_MEDIAN_M
    assert max(errors) <= _MAX_ERROR_M
