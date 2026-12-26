from __future__ import annotations

from datetime import UTC, datetime

import numpy as np
import pytest

from tests.fakes import georef_poi, osm_feature
from urbex_mapping.common.osm import OsmFeature
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.georeferenced_map import ControlPoint, GeoreferencedMap, Quality, WarpedPOI
from urbex_mapping.contracts.map_annotation import MapAnnotation, POICandidate
from urbex_mapping.contracts.map_diff import DiffEntry
from urbex_mapping.diff.compare import (
    HEIGHT_MAX_RADIUS_M,
    SPARSE_MAPPED,
    WEAK_MATCH_FRACTION,
    ModernLayer,
    compare_map,
    inside_ring,
    printed_height_m,
)

ORIGIN = (135.80, 35.00)
PROJECTION = LocalProjection(*ORIGIN)
RADIUS_M = 200.0


def _at(east_m: float, north_m: float = 0.0) -> tuple[float, float]:
    return PROJECTION.to_lonlat(east_m, north_m)


def _compare(
    pois: list[POICandidate],
    features: list[OsmFeature],
    *,
    quality: Quality = "ok",
    controls: list[ControlPoint] | None = None,
    footprint: list[tuple[float, float]] | None = None,
    in_frame: object = None,
    radius_m: float = RADIUS_M,
) -> dict[str | None, DiffEntry]:
    """Every POI placed at the origin with `radius_m`."""
    annotation = MapAnnotation(
        source_ref="test:sheet",
        asset_content_hash="h",
        page_kind="map",
        legend=[],
        pois=pois,
        annotated_at=datetime(2026, 12, 22, tzinfo=UTC),
        stage_version="understanding@test",
    )
    georeferenced = GeoreferencedMap(
        source_ref="test:sheet",
        asset_content_hash="h",
        annotation_content_hash="a",
        transform_kind="affine",
        pixel_to_lonlat=(1e-5, 0.0, ORIGIN[0], 0.0, -1e-5, ORIGIN[1]),
        control_points=controls or [],
        rejected_candidates=[],
        holdout_error_m_p90=100.0,
        quality=quality,
        quality_reasons=[],
        pois_modern=[WarpedPOI(poi_id=p.poi_id, lonlat=ORIGIN, uncertainty_radius_m=radius_m) for p in pois],
        georeferenced_at=datetime(2026, 12, 22, tzinfo=UTC),
        stage_version="georeference@test",
    )
    layer = ModernLayer.build(features, PROJECTION)
    entries = compare_map(annotation, georeferenced, layer, footprint or [], in_frame)  # type: ignore[arg-type]
    return {e.poi_id or (e.match.ref if e.match else None): e for e in entries}


def test_compare_map_a_name_nearby_matches_even_beyond_the_radius() -> None:
    entries = _compare([georef_poi(1, "東福寺", (0, 0))], [osm_feature(1, "東福寺", _at(350))])
    entry = entries["s-1"]
    assert (entry.status, entry.match_kind) == ("matched", "name")
    assert entry.match is not None and entry.match.distance_m == pytest.approx(350, abs=1)


def test_compare_map_a_contained_name_of_another_kind_is_no_match() -> None:
    underpass = osm_feature(1, "清閑寺横断地下道", _at(50), kinds=("tunnel",))
    entry = _compare([georef_poi(1, "清閑寺", (0, 0))], [underpass])["s-1"]
    assert (entry.status, entry.highlight_priority) == ("missing_in_modern", 1)


def test_compare_map_the_same_kind_within_the_radius_matches_by_kind_beyond_it_is_missing() -> None:
    near = _compare([georef_poi(1, None, (0, 0))], [osm_feature(1, "別寺", _at(150))])["s-1"]
    pois = [georef_poi(1, "某寺", (0, 0)).model_copy(update={"symbol": "卍"})]
    far = _compare(pois, [osm_feature(1, "別寺", _at(250))])["s-1"]

    assert near.status == "unclear"  # no label, no symbol: nothing to compare
    assert far.status == "missing_in_modern" and far.nearest_same_kind_m == pytest.approx(250, abs=1)
    symbol = georef_poi(2, None, (0, 0)).model_copy(update={"symbol": "卍"})
    matched = _compare([symbol], [osm_feature(1, "別寺", _at(150))])["s-2"]
    assert (matched.status, matched.match_kind) == ("matched", "kind")


def test_compare_map_a_missing_place_where_osm_is_sparse_is_a_likely_osm_gap() -> None:
    poi = georef_poi(1, "某寺", (0, 0))
    # Shrines 300–600 m away (beyond the radius, so no match); those past 1 km don't count.
    shrines = [osm_feature(n, f"社{n}", _at(300 + 10 * n), kinds=("shrine",)) for n in range(SPARSE_MAPPED)]
    far = [osm_feature(100 + n, f"遠{n}", _at(1500 + n), kinds=("shrine",)) for n in range(50)]

    sparse = _compare([poi], shrines[1:] + far)["s-1"]
    dense = _compare([poi], shrines)["s-1"]

    assert sparse.status == dense.status == "missing_in_modern"
    assert (sparse.mapped_within_1km, sparse.likely_osm_gap) == (SPARSE_MAPPED - 1, True)
    assert (dense.mapped_within_1km, dense.likely_osm_gap) == (SPARSE_MAPPED, False)


def test_compare_map_priority_puts_sites_before_transport_before_terrain() -> None:
    pois = [
        georef_poi(1, "某寺", (0, 0), icon_class="temple"),
        georef_poi(2, "某驛", (0, 0), icon_class="station"),
        georef_poi(3, "某山", (0, 0), icon_class="mountain"),
    ]
    entries = _compare(pois, [])
    assert [entries[f"s-{n}"].highlight_priority for n in (1, 2, 3)] == [1, 2, 3]


def test_compare_map_a_class_with_no_modern_counterpart_is_unclear() -> None:
    entry = _compare([georef_poi(1, "某館", (0, 0), icon_class="building")], [])["s-1"]
    assert (entry.status, entry.reason) == ("unclear", "no modern counterpart for building")


def test_compare_map_makes_no_missing_claim_from_a_map_that_is_not_ok() -> None:
    entry = _compare([georef_poi(1, "某寺", (0, 0))], [], quality="low_confidence")["s-1"]
    assert entry.status == "unclear" and entry.reason is not None and "low_confidence" in entry.reason


def test_compare_map_an_anchor_is_a_control_point_whatever_is_nearby() -> None:
    control = ControlPoint(
        old_pixel_xy=(0, 0),
        modern_lonlat=_at(40),
        source="poi_name",
        from_poi_id="s-1",
        modern_ref="osm:node/1",
        modern_name="東福寺",
        holdout_error_m=30.0,
    )
    entries = _compare([georef_poi(1, "東福寺", (0, 0))], [osm_feature(1, "東福寺", _at(40))], controls=[control])
    entry = entries["s-1"]
    assert entry.status == "control_point" and entry.match is not None
    assert entry.match.distance_m == pytest.approx(40, abs=1)
    assert "osm:node/1" not in entries  # its feature is used: not new_in_modern


def test_compare_map_a_place_outside_the_map_frame_is_unclear() -> None:
    entry = _compare([georef_poi(1, "某寺", (0, 0))], [], in_frame=lambda xy: False)["s-1"]
    assert (entry.status, entry.reason) == ("unclear", "outside the map frame (legend or margin)")


def test_compare_map_unmatched_features_of_mapped_kinds_inside_the_footprint_are_new() -> None:
    footprint = [_at(-1000, -1000), _at(1000, -1000), _at(1000, 1000), _at(-1000, 1000), _at(-1000, -1000)]
    features = [
        osm_feature(1, "東福寺", _at(30)),  # matched by name: not new
        osm_feature(2, "新寺", _at(600, 600)),  # new
        osm_feature(3, "遠寺", _at(3000)),  # outside the footprint
    ]
    entries = _compare([georef_poi(1, "東福寺", (0, 0))], features, footprint=footprint)
    assert entries["osm:node/2"].status == "new_in_modern" and entries["osm:node/2"].label == "新寺"
    assert "osm:node/1" not in entries and "osm:node/3" not in entries


def test_compare_map_a_gsi_symbol_matches_by_kind_but_is_never_new_nor_counted_as_osm() -> None:
    footprint = [_at(-1000, -1000), _at(1000, -1000), _at(1000, 1000), _at(-1000, 1000), _at(-1000, -1000)]
    symbol = osm_feature(1, None, _at(120)).model_copy(update={"ref": "gsi:symbol/16/1/1/0"})
    unused = osm_feature(2, None, _at(600, 600)).model_copy(update={"ref": "gsi:symbol/16/1/1/1"})
    pois = [georef_poi(1, "某寺", (0, 0)).model_copy(update={"symbol": "卍"}), georef_poi(2, "遠寺", (0, 0))]
    far = osm_feature(3, None, _at(5000, 5000))  # keeps the layer non-empty around POI 2's check

    entries = _compare(pois[:1], [symbol, unused], footprint=footprint)
    alone = _compare(pois[1:], [unused, far])["s-2"]

    assert (entries["s-1"].status, entries["s-1"].match_kind) == ("matched", "kind")
    assert entries["s-1"].match is not None and entries["s-1"].match.ref == "gsi:symbol/16/1/1/0"
    assert "gsi:symbol/16/1/1/1" not in entries  # not new_in_modern: that is OSM's to say
    assert alone.status == "missing_in_modern" and alone.mapped_within_1km == 0  # GSI's symbol 850 m off: not OSM


def test_compare_map_a_site_matched_by_kind_far_out_in_its_radius_is_a_weak_match_on_an_ok_fit() -> None:
    temple = georef_poi(1, None, (0, 0)).model_copy(update={"symbol": "卍"})
    pond = georef_poi(2, None, (0, 0), icon_class="pond").model_copy(update={"symbol": "池"})
    edge = WEAK_MATCH_FRACTION * RADIUS_M + 20
    features = [osm_feature(1, None, _at(edge)), osm_feature(2, None, _at(edge), kinds=("water",))]

    far = _compare([temple, pond], features)
    close = _compare([temple], [osm_feature(1, None, _at(WEAK_MATCH_FRACTION * RADIUS_M - 20))])["s-1"]
    poor_fit = _compare([temple], features[:1], quality="low_confidence")["s-1"]

    assert (far["s-1"].status, far["s-1"].match_kind, far["s-1"].weak_match) == ("matched", "kind", True)
    assert not far["s-2"].weak_match  # terrain: not a site that could be lost
    assert close.status == "matched" and not close.weak_match
    assert poor_fit.status == "matched" and not poor_fit.weak_match  # no loss claims from a poor fit (spec §3)


def _survey_point(ref: int, height_m: float, lonlat: tuple[float, float]) -> OsmFeature:
    return osm_feature(ref, None, lonlat, ("survey_point",)).model_copy(
        update={"ref": f"gsi:elevation/16/1/1/{ref}", "height_m": height_m}
    )


def test_compare_map_a_mountain_matches_a_survey_point_of_its_printed_height_within_the_radius() -> None:
    peak = georef_poi(1, None, (0, 0), icon_class="mountain").model_copy(
        update={"symbol": "△", "description": "triangulation point 451.8 m"}
    )
    agrees = _survey_point(1, 453.2, _at(150))
    differs = _survey_point(2, 440.0, _at(50))
    beyond = _survey_point(3, 451.8, _at(RADIUS_M + 50))

    matched = _compare([peak], [differs, agrees, beyond])["s-1"]
    missing = _compare([peak], [differs, beyond])["s-1"]

    assert (matched.status, matched.match_kind) == ("matched", "height")
    assert matched.match is not None and (matched.match.ref, matched.match.height_m) == (agrees.ref, 453.2)
    assert missing.status == "missing_in_modern"


def test_compare_map_a_height_match_is_sought_no_farther_than_the_cap_whatever_the_radius() -> None:
    peak = georef_poi(1, None, (0, 0), icon_class="mountain").model_copy(update={"symbol": "・380.9"})
    far = _survey_point(1, 380.9, _at(HEIGHT_MAX_RADIUS_M + 100))

    entry = _compare([peak], [far], radius_m=HEIGHT_MAX_RADIUS_M * 3)["s-1"]

    assert entry.status == "missing_in_modern"


def test_compare_map_a_survey_point_never_matches_by_kind_nor_counts_as_mapped() -> None:
    peak = georef_poi(1, None, (0, 0), icon_class="mountain").model_copy(update={"symbol": "△"})  # no height read
    temple = georef_poi(2, "某寺", (0, 0)).model_copy(update={"description": "temple at 120 m"})

    entries = _compare([peak, temple], [_survey_point(1, 120.0, _at(10))])

    assert entries["s-1"].status == "missing_in_modern" and entries["s-1"].mapped_within_1km == 0
    assert entries["s-2"].status == "missing_in_modern"  # a temple is not compared by height


@pytest.mark.parametrize(
    ("symbol", "description", "height"),
    [
        ("・380.9", "elevation point 380.9 m", 380.9),
        ("△", "triangulation point marked 681.1 m on a wooded ridge", 681.1),
        ("・", "spot height 136 m beside the valley road", 136.0),
        ("・", "elevation point 21?.? m at map edge", None),
        ("△", "triangulation point marked △ with height", None),
        (None, "2 tracks cross the ridge", None),
    ],
)
def test_printed_height_m_reads_the_figure_from_the_symbol_or_description(
    symbol: str | None, description: str, height: float | None
) -> None:
    poi = georef_poi(1, None, (0, 0), icon_class="mountain").model_copy(
        update={"symbol": symbol, "description": description}
    )
    assert printed_height_m(poi) == height


def test_modern_layer_distance_is_zero_inside_a_feature_and_to_its_edge_outside() -> None:
    (w, s), (e, n) = _at(-100, -100), _at(100, 100)
    grounds = OsmFeature(ref="osm:way/1", name=None, kinds=("temple",), lonlat=ORIGIN, bounds=(w, s, e, n))
    layer = ModernLayer.build([grounds], PROJECTION)
    assert layer.distances_m(ORIGIN)[0] == 0
    assert layer.distances_m(_at(400))[0] == pytest.approx(300, abs=1)
    assert layer.distances_m(_at(0, 100))[0] == pytest.approx(0, abs=1e-6)  # on its edge


def test_inside_ring_even_odd() -> None:
    square = np.array([(0, 0), (10, 0), (10, 10), (0, 10), (0, 0)], dtype=float)
    assert inside_ring(square, (5, 5)) and not inside_ring(square, (15, 5))
