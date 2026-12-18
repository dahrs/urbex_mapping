from __future__ import annotations

import pytest

from tests.fakes import georef_poi, osm_feature
from urbex_mapping.georeference.anchors import find_candidates, is_anchor_label, name_key, name_matches
from urbex_mapping.georeference.projection import LocalProjection

PROJECTION = LocalProjection(135.8, 34.95)


def test_name_key_modernises_forms_and_drops_a_trailing_station_suffix() -> None:
    assert name_key("稻荷驛") == "稲荷"
    assert name_key("駅") == "駅"  # too short to drop
    assert name_key("京都駅") == "京都"


@pytest.mark.parametrize(
    ("label", "name"),
    [
        ("勸修寺", "勧修寺"),  # old vs new form
        ("稻荷驛", "稲荷"),
        ("??天皇陵", "朱雀天皇陵"),  # wildcards, same length
        ("東福寺", "東福寺本堂"),  # containment, 3+ characters
        ("妙法院", "妙法院門跡"),
    ],
)
def test_name_matches(label: str, name: str) -> None:
    assert name_matches(label, name)


@pytest.mark.parametrize(
    ("label", "name"),
    [
        ("??天皇陵", "天皇陵"),  # wildcards need the same length
        ("東山", "東山区"),  # containment needs 3+ characters
        ("仁明天皇陵", "朱雀天皇陵"),
        ("?寺", "東福寺"),
    ],
)
def test_name_does_not_match(label: str, name: str) -> None:
    assert not name_matches(label, name)


def test_is_anchor_label_needs_an_accepted_poi_with_two_legible_characters() -> None:
    assert is_anchor_label(georef_poi(0, "東福寺", (0, 0)))
    assert is_anchor_label(georef_poi(0, "?福寺", (0, 0)))
    assert not is_anchor_label(georef_poi(0, "??寺", (0, 0)))
    assert not is_anchor_label(georef_poi(0, "東福寺", (0, 0), status="needs_review"))
    assert not is_anchor_label(georef_poi(0, None, (0, 0)))


def test_find_candidates_merges_one_site_mapped_twice_but_keeps_namesakes_apart() -> None:
    features = [
        osm_feature(1, "八幡神社", (135.80, 34.95)),
        osm_feature(2, "八幡神社", (135.8005, 34.9503)),  # same site, ~55 m away
        osm_feature(3, "八幡神社", (135.85, 34.95)),  # another shrine, ~4.6 km away
        osm_feature(4, "東福寺", (135.77, 34.97)),
        osm_feature(5, None, (135.77, 34.97)),
    ]
    pois = [georef_poi(0, "八幡神社", (10, 10)), georef_poi(1, "東福寺", (20, 20)), georef_poi(2, "清水寺", (30, 30))]
    places = find_candidates(pois, features, PROJECTION)

    assert [(p.poi.poi_id, len(p.candidates), p.unique) for p in places] == [("s-0", 2, False), ("s-1", 1, True)]
    assert places[1].candidates[0].feature.ref == "osm:node/4"
    x, y = places[1].candidates[0].x_m, places[1].candidates[0].y_m
    assert PROJECTION.to_lonlat(x, y) == pytest.approx((135.77, 34.97))


def test_find_candidates_looks_up_a_two_character_name_by_equality_only() -> None:
    features = [osm_feature(1, "稲荷", (135.8, 34.95)), osm_feature(2, "伏見稲荷", (135.8, 34.96))]
    places = find_candidates([georef_poi(0, "稻荷", (0, 0))], features, PROJECTION)
    assert [c.feature.ref for c in places[0].candidates] == ["osm:node/1"]


def test_find_candidates_with_a_leading_illegible_character_searches_every_name() -> None:
    features = [osm_feature(1, "東福寺", (135.8, 34.95))]
    assert len(find_candidates([georef_poi(0, "?福寺", (0, 0))], features, PROJECTION)) == 1
