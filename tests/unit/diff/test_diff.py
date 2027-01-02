from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from tests.fakes import (
    FakeGazetteer,
    FakeLlm,
    georef_poi,
    osm_feature,
    sheet_lonlat,
    store_raw_asset,
    synthetic_sheet,
)
from urbex_mapping.common.llm_cache import ResponseCache
from urbex_mapping.contracts.georeferenced_map import FrameCheck, GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation, POICandidate
from urbex_mapping.contracts.map_diff import DiffEntry, MapDiff
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent, RawMapAsset
from urbex_mapping.diff.diff import diff_assets, footprint, frame_test, stage_version
from urbex_mapping.diff.symbol_check import SymbolChecker
from urbex_mapping.georeference.georeference import Georeferencer, file_hash

PRIOR_BOX = (135.6, 34.8, 136.0, 35.15)


def _placed(tmp_path: Path, extra: tuple[POICandidate, ...] = ()) -> tuple[RawMapAsset, Path]:
    """A synthetic sheet annotated and georeferenced on disk, as stages 1–3 leave it; `extra` places added."""
    from urbex_mapping.common.geo import BBox

    raw = tmp_path / "raw"
    image = Image.new("RGB", (5000, 4000) if extra else (64, 48), "white")
    for n, poi in enumerate(extra):  # a different mark at each, so the symbol check sees different crops
        x, y = poi.pixel_xy
        ImageDraw.Draw(image).rectangle((x - 3 - n, y - 3, x + 3 + n, y + 3), fill="black")
    asset = store_raw_asset(raw, image, source_ref="test:sheet")
    asset = asset.model_copy(update={"width": 5000, "height": 4000})
    pois, features = synthetic_sheet()
    pois += extra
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


# A "shrine" on an unnamed temple of today's map, with no shrine for kilometres; and a temple with nothing near it.
_SHRINE_BY_A_TEMPLE = georef_poi(50, None, (1330, 420), icon_class="shrine").model_copy(update={"symbol": "⛩"})
_TEMPLE_TODAY = osm_feature(60, None, sheet_lonlat(1330, 420))
_LONE_TEMPLE = georef_poi(51, None, (4800, 3800)).model_copy(update={"symbol": "卍"})


def _checker(tmp_path: Path, letters: dict[str, list[str]]) -> tuple[SymbolChecker, FakeLlm]:
    """Replies in call order: the shrine by the temple, then the lone temple (pois_modern order)."""
    replies = iter([letters["shrine"], letters["temple"]])
    llm = FakeLlm(lambda text, images: json.dumps({"symbols": [{"letter": x, "seen": "x"} for x in next(replies)]}))
    return SymbolChecker(llm, ResponseCache(tmp_path / "llm_cache")), llm


def _today() -> FakeGazetteer:
    return FakeGazetteer([*synthetic_sheet()[1], _TEMPLE_TODAY])


def _entries(processed: Path, asset: RawMapAsset) -> dict[str, DiffEntry]:
    diff = MapDiff.model_validate_json((processed / "diff" / f"{asset.content_hash}.json").read_text("utf-8"))
    return {e.poi_id: e for e in diff.entries if e.poi_id is not None}


def test_diff_assets_compares_a_place_again_as_the_kind_its_symbol_shows(tmp_path: Path) -> None:
    asset, processed = _placed(tmp_path, (_SHRINE_BY_A_TEMPLE, _LONE_TEMPLE))
    checker, _ = _checker(tmp_path, {"shrine": ["B", "H"], "temple": ["B"]})

    diff_assets([asset], processed, tmp_path / "raw", _today(), checker)

    shrine = _entries(processed, asset)["s-50"]
    assert (shrine.status, shrine.match_kind, shrine.icon_class) == ("matched", "kind", "temple")
    assert (shrine.symbol_check, shrine.read_as) == ("reclassified", "shrine")


def test_diff_assets_keeps_a_place_whose_symbol_is_not_seen_but_flags_it(tmp_path: Path) -> None:
    asset, processed = _placed(tmp_path, (_SHRINE_BY_A_TEMPLE, _LONE_TEMPLE))
    checker, _ = _checker(tmp_path, {"shrine": ["A"], "temple": ["X"]})

    diff_assets([asset], processed, tmp_path / "raw", _today(), checker)

    entries = _entries(processed, asset)
    assert (entries["s-51"].status, entries["s-51"].symbol_check) == ("missing_in_modern", "not_seen")
    assert (entries["s-50"].status, entries["s-50"].symbol_check, entries["s-50"].read_as) == (
        "missing_in_modern",
        "confirmed",
        None,
    )


def test_diff_assets_checks_only_listed_places_without_a_name_for_their_kind(tmp_path: Path) -> None:
    asset, processed = _placed(tmp_path, (_SHRINE_BY_A_TEMPLE, _LONE_TEMPLE))
    checker, llm = _checker(tmp_path, {"shrine": ["A"], "temple": ["B"]})

    diff_assets([asset], processed, tmp_path / "raw", _today(), checker)

    entries = _entries(processed, asset)
    assert len(llm.calls) == 2  # the two nameless places; not the anchors, matches or the castle (no symbol kind)
    assert entries["s-30"].symbol_check == "named"  # 仁明天皇陵: 陵 says tomb
    assert entries["s-31"].symbol_check is None and entries["s-40"].symbol_check is None


def test_stage_version_changes_with_the_symbol_check(tmp_path: Path) -> None:
    checker, _ = _checker(tmp_path, {"shrine": [], "temple": []})
    assert stage_version("fake") != stage_version("fake", checker)
    assert checker.version in stage_version("fake", checker)
