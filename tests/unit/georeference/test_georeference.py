from __future__ import annotations

import math
from datetime import UTC, datetime
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import (
    ANCHOR_NAMES,
    FakeGazetteer,
    georef_poi,
    sheet_lonlat,
    store_raw_asset,
    synthetic_sheet,
)
from urbex_mapping.common.geo import BBox
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation, POICandidate
from urbex_mapping.contracts.raw_map_asset import RawMapAsset, SourceGeoreference
from urbex_mapping.georeference.georeference import Georeferencer, file_hash, georeference_assets
from urbex_mapping.georeference.projection import LocalProjection

PRIOR = BBox(135.6, 34.8, 136.0, 35.15)


def _annotation(asset: RawMapAsset, pois: list[POICandidate], page_kind: str = "map") -> MapAnnotation:
    return MapAnnotation.model_validate(
        {
            "source_ref": asset.source_ref,
            "asset_content_hash": asset.content_hash,
            "page_kind": page_kind,
            "legend": [],
            "pois": [p.model_dump() for p in pois],
            "annotated_at": datetime(2026, 12, 17, tzinfo=UTC),
            "stage_version": "understanding@test",
        }
    )


def _asset(tmp_path: Path, **changes: object) -> RawMapAsset:
    asset = store_raw_asset(tmp_path / "raw", Image.new("L", (64, 48)), source_ref="test:sheet")
    return asset.model_copy(update={"width": 5000, "height": 4000, **changes})


def _metres(a: tuple[float, float], b: tuple[float, float]) -> float:
    p = LocalProjection(*a)
    return math.dist((0, 0), p.to_m(*b))


def test_georeference_fits_the_sheet_from_its_names(tmp_path: Path) -> None:
    pois, features = synthetic_sheet()
    asset = _asset(tmp_path)
    result = Georeferencer(FakeGazetteer(features)).georeference(_annotation(asset, pois), "h", asset, PRIOR)

    assert (result.quality, result.transform_kind, result.quality_reasons) == ("ok", "affine", [])
    assert {cp.modern_name for cp in result.control_points} == {
        n.replace("勸", "勧").replace("寶", "宝").replace("隨", "随") for n in ANCHOR_NAMES
    } | {"八幡神社"}  # the repeated name joins as an inlier; misreads and review places do not
    assert all(cp.source == "poi_name" and cp.from_poi_id and cp.holdout_error_m < 150 for cp in result.control_points)
    assert {r.label: r.reason for r in result.rejected_candidates} == {
        "仁明天皇陵": "outside_fit",
        "伏見城": "outside_fit",
    }
    # The fit lands every place, anchors or not, within ~60 m of its true position.
    for warped in result.pois_modern:
        poi = next(p for p in pois if p.poi_id == warped.poi_id)
        assert _metres(warped.lonlat, sheet_lonlat(*poi.pixel_xy)) < 60, poi.label_text
    assert len(result.pois_modern) == len(pois)


def test_georeference_affine_in_degrees_matches_the_warped_pois(tmp_path: Path) -> None:
    pois, features = synthetic_sheet()
    asset = _asset(tmp_path)
    result = Georeferencer(FakeGazetteer(features)).georeference(_annotation(asset, pois), "h", asset, PRIOR)
    assert result.pixel_to_lonlat is not None
    a, b, c, d, e, f = result.pixel_to_lonlat
    for warped in result.pois_modern:
        px, py = next(p.pixel_xy for p in pois if p.poi_id == warped.poi_id)
        assert (a * px + b * py + c, d * px + e * py + f) == pytest.approx(warped.lonlat, abs=1e-6)


def test_georeference_radius_grows_away_from_the_anchors(tmp_path: Path) -> None:
    pois, features = synthetic_sheet()
    far = georef_poi(90, None, (9000, 9000))  # well outside the anchors
    asset = _asset(tmp_path)
    result = Georeferencer(FakeGazetteer(features)).georeference(_annotation(asset, [*pois, far]), "h", asset, PRIOR)
    radius = {w.poi_id: w.uncertainty_radius_m for w in result.pois_modern}
    assert radius["s-0"] >= (result.holdout_error_m_p90 or 0)
    assert radius["s-90"] > radius["s-0"] + 100


def test_georeference_gates_a_fit_with_too_few_anchors(tmp_path: Path) -> None:
    pois, features = synthetic_sheet()
    asset = _asset(tmp_path)
    result = Georeferencer(FakeGazetteer(features), min_anchors=20).georeference(
        _annotation(asset, pois), "h", asset, PRIOR
    )
    assert result.quality == "low_confidence"
    assert result.quality_reasons == ["11 anchors < 20"]
    assert result.pois_modern  # still warped: stage 4 decides what not to claim


def test_georeference_gates_a_high_leave_one_out_error(tmp_path: Path) -> None:
    pois, features = synthetic_sheet()
    asset = _asset(tmp_path)
    result = Georeferencer(FakeGazetteer(features), max_holdout_p90_m=1.0).georeference(
        _annotation(asset, pois), "h", asset, PRIOR
    )
    assert result.quality == "low_confidence"
    assert result.quality_reasons[0].startswith("leave-one-out p90")


def test_georeference_without_a_consistent_fit_fails_and_warps_nothing(tmp_path: Path) -> None:
    pois, features = synthetic_sheet()
    asset = _asset(tmp_path)
    result = Georeferencer(FakeGazetteer(features[:2])).georeference(_annotation(asset, pois), "h", asset, PRIOR)
    assert (result.quality, result.transform_kind, result.pixel_to_lonlat, result.pois_modern) == (
        "failed",
        "none",
        None,
        [],
    )
    assert {r.reason for r in result.rejected_candidates} == {"no_fit"}


def test_georeference_skips_pages_that_are_not_maps_without_asking_the_gazetteer(tmp_path: Path) -> None:
    gazetteer = FakeGazetteer([])
    asset = _asset(tmp_path)
    result = Georeferencer(gazetteer).georeference(_annotation(asset, [], page_kind="cover"), "h", asset, PRIOR)
    assert (result.quality, result.quality_reasons) == ("failed", ["page kind is cover, not a map"])
    assert gazetteer.calls == []


def test_georeference_adopts_a_source_alignment_as_unverified(tmp_path: Path) -> None:
    bounds = (135.70, 34.90, 135.80, 34.98)
    asset = _asset(tmp_path, georeference=SourceGeoreference(crs="EPSG:3857", bounds_lonlat=bounds))
    pois = [georef_poi(0, "東福寺", (0, 0)), georef_poi(1, None, (5000, 4000)), georef_poi(2, None, (2500, 2000))]
    gazetteer = FakeGazetteer([])
    result = Georeferencer(gazetteer).georeference(_annotation(asset, pois), "h", asset, PRIOR)

    assert (result.transform_kind, result.quality) == ("source_provided", "unverified")
    lonlats = [w.lonlat for w in result.pois_modern]
    assert lonlats[0] == pytest.approx((135.70, 34.98)) and lonlats[1] == pytest.approx((135.80, 34.90))
    assert lonlats[2] == pytest.approx((135.75, 34.94))
    assert gazetteer.calls == []


def test_georeferencer_needs_at_least_four_anchors_for_its_gate() -> None:
    with pytest.raises(ValueError, match="at least 4"):
        Georeferencer(FakeGazetteer([]), min_anchors=3)


def test_georeference_assets_writes_skips_and_redoes_on_a_new_annotation(tmp_path: Path) -> None:
    pois, features = synthetic_sheet()
    asset = _asset(tmp_path)
    missing = _asset(tmp_path, content_hash="f" * 64, source_ref="test:other")
    understanding, out = tmp_path / "understanding", tmp_path / "georeference"
    understanding.mkdir()
    annotation_file = understanding / f"{asset.content_hash}.json"
    annotation_file.write_text(_annotation(asset, pois).model_dump_json(), "utf-8")
    gazetteer = FakeGazetteer(features)
    georeferencer = Georeferencer(gazetteer)

    report = georeference_assets([asset, missing], understanding, out, georeferencer, PRIOR)
    assert (report.georeferenced, report.skipped, report.no_annotation, report.quality) == (1, 0, 1, {"ok": 1})
    written = GeoreferencedMap.model_validate_json((out / f"{asset.content_hash}.json").read_text("utf-8"))
    assert written.annotation_content_hash == file_hash(annotation_file)
    assert written.stage_version == georeferencer.stage_version

    again = georeference_assets([asset], understanding, out, georeferencer, PRIOR)
    assert (again.georeferenced, again.skipped) == (0, 1)
    assert len(gazetteer.calls) == 1

    annotation_file.write_text(_annotation(asset, pois[:-1]).model_dump_json(), "utf-8")  # stage 2 re-ran
    redone = georeference_assets([asset], understanding, out, georeferencer, PRIOR)
    assert redone.georeferenced == 1


def test_stage_version_names_the_gates() -> None:
    assert Georeferencer(FakeGazetteer([]), min_anchors=8, max_holdout_p90_m=250).stage_version.endswith("gates:8,250")
