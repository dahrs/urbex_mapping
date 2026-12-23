"""Stage 4 on a real sheet (spec §4, §6): spike 07's 京都東南部 sheet, fitted by stage 3 from its fixture, against
today's OpenStreetMap around it (`data/fixtures/diff/`, recorded from the Geofabrik extract). Expected: spike 08's
findings — the noon-gun battery and the vanished 御陵 tram stop are missing, 22 accepted places in all."""

from __future__ import annotations

import json
from collections import Counter

import pytest

from tests.acceptance.test_georeference import _DIR, _REGION, _asset
from tests.fakes import FIXTURES, FakeGazetteer
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.osm import OsmFeature
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.map_diff import DiffEntry
from urbex_mapping.diff.compare import ModernLayer, compare_map
from urbex_mapping.georeference.georeference import Georeferencer

_TODAY = FIXTURES / "diff" / "stanford_xk687yp0207" / "osm_features.json"


@pytest.fixture(scope="module")
def entries() -> list[DiffEntry]:
    annotation = MapAnnotation.model_validate_json((_DIR / "annotation.json").read_text("utf-8"))
    names = [OsmFeature.model_validate(f) for f in json.loads((_DIR / "osm_features.json").read_text("utf-8"))]
    georeferenced = Georeferencer(FakeGazetteer(names)).georeference(annotation, "fixture", _asset(annotation), _REGION)
    assert georeferenced.quality == "ok"
    today = json.loads(_TODAY.read_text("utf-8"))
    features = [OsmFeature.model_validate(f) for f in today["features"]]
    layer = ModernLayer.build(features, LocalProjection.centred_on(BBox(*today["area"])))
    found = compare_map(annotation, georeferenced, layer, [])
    assert sum(e.status == "control_point" for e in found) == len(georeferenced.control_points)
    return found


def _one(entries: list[DiffEntry], label: str) -> DiffEntry:
    (entry,) = [e for e in entries if e.label == label]
    return entry


def test_the_noon_gun_battery_is_a_lost_site_with_nothing_military_for_kilometres(entries: list[DiffEntry]) -> None:
    battery = _one(entries, "鴨?午砲台")
    assert (battery.status, battery.highlight_priority) == ("missing_in_modern", 1)
    assert battery.nearest_same_kind_m is not None and battery.nearest_same_kind_m > 2000


def test_the_goryo_tram_stop_is_lost_and_today_s_station_is_hundreds_of_metres_away(entries: list[DiffEntry]) -> None:
    stop = _one(entries, "御陵")
    assert (stop.status, stop.highlight_priority) == ("missing_in_modern", 2)
    assert stop.nearest_same_kind_m == pytest.approx(640, abs=60)


def test_a_temple_still_there_matches_by_name(entries: list[DiffEntry]) -> None:
    tofukuji = _one(entries, "東福寺")
    assert (tofukuji.status, tofukuji.match_kind) == ("matched", "name")


def test_accepted_places_missing_today_are_spike_08_s_22_mostly_terrain(entries: list[DiffEntry]) -> None:
    missing = Counter(
        e.highlight_priority for e in entries if e.status == "missing_in_modern" and e.review_status == "auto_accepted"
    )
    assert sum(missing.values()) == pytest.approx(22, abs=4)
    assert missing[3] > missing[1] + missing[2]  # terrain: mostly OSM gaps, kept at the lowest priority


def test_anchors_are_never_reported_matched_or_missing(entries: list[DiffEntry]) -> None:
    anchors = [e for e in entries if e.status == "control_point"]
    assert len(anchors) >= 25
    assert all(e.match is not None and e.highlight_priority is None for e in anchors)
