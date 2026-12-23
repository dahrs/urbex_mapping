from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import FakeGazetteer, sheet_lonlat, store_raw_asset, synthetic_sheet
from urbex_mapping.contracts.georeferenced_map import FrameCheck, GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.map_diff import MapDiff
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent, RawMapAsset
from urbex_mapping.diff.diff import diff_assets, footprint, frame_test
from urbex_mapping.georeference.georeference import Georeferencer, file_hash

PRIOR_BOX = (135.6, 34.8, 136.0, 35.15)


def _placed(tmp_path: Path) -> tuple[RawMapAsset, Path]:
    """A synthetic sheet annotated and georeferenced on disk, as stages 1–3 leave it."""
    from urbex_mapping.common.geo import BBox

    raw = tmp_path / "raw"
    asset = store_raw_asset(raw, Image.new("RGB", (64, 48), "white"), source_ref="test:sheet")
    asset = asset.model_copy(update={"width": 5000, "height": 4000})
    pois, features = synthetic_sheet()
    annotation = MapAnnotation(
        source_ref=asset.source_ref,
        asset_content_hash=asset.content_hash,
        page_kind="map",
        legend=[],
        pois=pois,
        annotated_at=datetime(2026, 12, 22, tzinfo=UTC),
        stage_version="understanding@test",
    )
    processed = tmp_path / "processed"
    annotation_path = processed / "understanding" / f"{asset.content_hash}.json"
    annotation_path.parent.mkdir(parents=True)
    annotation_path.write_text(annotation.model_dump_json(), "utf-8")
    fit = Georeferencer(FakeGazetteer(features)).georeference(
        annotation, file_hash(annotation_path), asset, BBox(*PRIOR_BOX)
    )
    georef_path = processed / "georeference" / f"{asset.content_hash}.json"
    georef_path.parent.mkdir(parents=True)
    georef_path.write_text(fit.model_dump_json(), "utf-8")
    return asset, processed


def test_diff_assets_writes_each_map_then_all_maps_and_the_page_and_skips_on_rerun(tmp_path: Path) -> None:
    asset, processed = _placed(tmp_path)
    gazetteer = FakeGazetteer(synthetic_sheet()[1])

    first = diff_assets([asset], processed, tmp_path / "raw", gazetteer)
    again = diff_assets([asset], processed, tmp_path / "raw", gazetteer)

    assert (first.diffed, again.diffed, again.skipped) == (1, 0, 1)
    out = processed / "diff"
    diff = MapDiff.model_validate_json((out / f"{asset.content_hash}.json").read_text("utf-8"))
    assert diff.map_quality == "ok" and first.status["control_point"] == 11
    assert json.loads((out / f"{asset.content_hash}.geojson").read_text("utf-8"))["type"] == "FeatureCollection"
    assert {f["properties"]["kind"] for f in json.loads((out / "all.geojson").read_text("utf-8"))["features"]} == {
        "footprint",
        "entry",
    }
    assert "Lost places review" in (out / "index.html").read_text("utf-8")


def test_diff_assets_waits_for_stage_3_to_refit_a_changed_annotation(tmp_path: Path) -> None:
    asset, processed = _placed(tmp_path)
    annotation_path = processed / "understanding" / f"{asset.content_hash}.json"
    annotation_path.write_text(annotation_path.read_text("utf-8").replace("test:sheet", "test:sheet "), "utf-8")

    report = diff_assets([asset], processed, tmp_path / "raw", FakeGazetteer([]))

    assert (report.diffed, report.not_ready) == (0, 1)


def _fit(frame: FrameCheck | None = None) -> GeoreferencedMap:
    west, north = sheet_lonlat(0, 0)
    a, e = sheet_lonlat(1, 0)[0] - west, sheet_lonlat(0, 1)[1] - north
    return GeoreferencedMap(
        source_ref="test:sheet",
        asset_content_hash="h",
        annotation_content_hash="a",
        transform_kind="affine",
        pixel_to_lonlat=(a, 0.0, west, 0.0, e, north),
        control_points=[],
        rejected_candidates=[],
        holdout_error_m_p90=100.0,
        quality="ok",
        quality_reasons=[],
        frame_check=frame,
        pois_modern=[],
        georeferenced_at=datetime(2026, 12, 22, tzinfo=UTC),
        stage_version="georeference@test",
    )


def test_footprint_is_the_found_frame_else_the_whole_image(tmp_path: Path) -> None:
    asset = store_raw_asset(tmp_path, Image.new("L", (10, 10)), source_ref="t").model_copy(
        update={"width": 5000, "height": 4000}
    )
    frame = FrameCheck(corners_px=[(500, 400), (4500, 400), (500, 3600), (4500, 3600)], error_m_median=1, error_m_max=2)

    assert footprint(_fit(), asset)[:3] == [sheet_lonlat(0, 0), sheet_lonlat(5000, 0), sheet_lonlat(5000, 4000)]
    ring = footprint(_fit(frame), asset)
    assert ring[0] == pytest.approx(sheet_lonlat(500, 400)) and ring[0] == ring[-1]


def test_frame_test_uses_the_found_frame_or_the_catalogue_frame_through_the_fit(tmp_path: Path) -> None:
    asset = store_raw_asset(tmp_path, Image.new("L", (10, 10)), source_ref="t").model_copy(
        update={"width": 5000, "height": 4000}
    )
    frame = FrameCheck(corners_px=[(500, 400), (4500, 400), (500, 3600), (4500, 3600)], error_m_median=1, error_m_max=2)
    found = frame_test(_fit(frame), asset)
    assert found is not None and found((2500, 2000)) and found((510, 410)) and not found((4800, 2000))

    (west, north), (east, south) = sheet_lonlat(500, 400), sheet_lonlat(4500, 3600)
    extent = CatalogueExtent(bounds_lonlat=(west, south, east, north), datum="wgs84")
    predicted = frame_test(_fit(), asset.model_copy(update={"catalogue_extent": extent}))
    assert predicted is not None and predicted((2500, 2000)) and not predicted((4950, 2000))
    assert predicted((4600, 2000))  # within the fit's error margin (~350 m ≈ 160 px here)
    assert frame_test(_fit(), asset) is None
