from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest

from tests.fakes import FakeGazetteer, osm_feature
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.http import HttpResponse
from urbex_mapping.common.osm import (
    QUERIES,
    CombinedGazetteer,
    ElementType,
    OsmGazetteer,
    grid_tiles,
    kinds_of,
    parse_elements,
    selected,
)

BOX = BBox(135.7, 34.9, 135.8, 35.0)  # exactly one grid tile


class _Fetcher:
    """Answers per endpoint: a list of responses (or exceptions) consumed in order."""

    def __init__(self, answers: dict[str, list[HttpResponse | Exception]]) -> None:
        self._answers = answers
        self.urls: list[str] = []

    def get(self, url: str) -> HttpResponse:
        self.urls.append(url)
        endpoint = url.split("?")[0]
        answer = self._answers[endpoint].pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def _ok(elements: list[dict[str, object]], remark: str | None = None) -> HttpResponse:
    body: dict[str, object] = {"elements": elements}
    if remark:
        body["remark"] = remark
    return HttpResponse("u", 200, "application/json", json.dumps(body).encode())


NODE = {
    "type": "node",
    "id": 1,
    "lat": 34.95,
    "lon": 135.8,
    "tags": {"amenity": "place_of_worship", "religion": "buddhist", "name": "東福寺"},
}
WAY = {
    "type": "way",
    "id": 2,
    "bounds": {"minlat": 34.90, "minlon": 135.70, "maxlat": 34.92, "maxlon": 135.74},
    "tags": {"natural": "water", "name": "巨椋池"},
}


@pytest.mark.parametrize(
    ("tags", "kinds"),
    [
        ({"amenity": "place_of_worship", "religion": "buddhist"}, {"temple"}),
        ({"amenity": "place_of_worship", "religion": "shinto"}, {"shrine"}),
        ({"amenity": "place_of_worship"}, {"temple", "shrine"}),  # religion unknown: either
        ({"building": "shrine"}, {"shrine"}),
        ({"historic": "tomb"}, {"historic", "tomb"}),
        ({"historic": "memorial"}, set()),  # a memorial stone is not a lost-place counterpart
        ({"historic": "wayside_shrine"}, {"historic", "temple", "shrine"}),
        ({"amenity": "prison"}, {"government"}),
        ({"railway": "station"}, {"station"}),
        ({"bridge": "yes", "highway": "primary"}, {"bridge"}),
        ({"bridge": "no"}, set()),
        ({"waterway": "river"}, {"waterway"}),
        ({"natural": "peak"}, {"peak"}),
        ({"shop": "bakery"}, set()),
    ],
)
def test_kinds_of_maps_tags_to_kinds(tags: dict[str, str], kinds: set[str]) -> None:
    assert kinds_of(tags) == kinds


def test_parse_elements_places_ways_at_their_bounds_centre_and_drops_unplaceable_or_kindless() -> None:
    no_geometry = {"type": "relation", "id": 3, "tags": {"natural": "water"}}
    kindless = {"type": "node", "id": 4, "lat": 35.0, "lon": 135.8, "tags": {"shop": "bakery"}}
    features = parse_elements([NODE, WAY, no_geometry, kindless])

    assert [f.ref for f in features] == ["osm:node/1", "osm:way/2"]
    assert features[0].lonlat == (135.8, 34.95) and features[0].bounds == (135.8, 34.95, 135.8, 34.95)
    assert features[1].lonlat == pytest.approx((135.72, 34.91))
    assert features[1].bounds == (135.70, 34.90, 135.74, 34.92)


def test_gazetteer_asks_each_query_once_then_reads_the_cache(tmp_path: Path) -> None:
    fetcher = _Fetcher({"https://a/api": [_ok([NODE]) if i == 0 else _ok([WAY, NODE]) for i in range(len(QUERIES))]})
    gazetteer = OsmGazetteer(fetcher, tmp_path, endpoints=("https://a/api",))

    first = gazetteer.features(BOX)
    assert len(fetcher.urls) == len(QUERIES)
    assert sorted(f.ref for f in first) == ["osm:node/1", "osm:way/2"]  # overlapping queries: each element once
    assert gazetteer.features(BOX) == first
    assert len(fetcher.urls) == len(QUERIES)  # cached


def test_gazetteer_sends_the_bbox_in_overpass_order(tmp_path: Path) -> None:
    fetcher = _Fetcher({"https://a/api": [_ok([]) for _ in QUERIES]})
    OsmGazetteer(fetcher, tmp_path, endpoints=("https://a/api",)).features(BOX)
    query = parse_qs(urlsplit(fetcher.urls[0]).query)["data"][0]
    assert "(34.90000,135.70000,35.00000,135.80000)" in query  # south, west, north, east
    assert query.endswith("out tags bb;")


def test_gazetteer_falls_back_on_a_failed_or_partial_answer_and_never_caches_it(tmp_path: Path) -> None:
    bad = HttpResponse("u", 200, "text/html", b"<html>busy</html>")
    first: list[HttpResponse | Exception] = [ConnectionError("HTTP 504"), _ok([NODE], remark="runtime error"), bad]
    answers: dict[str, list[HttpResponse | Exception]] = {
        "https://a/api": first + [ConnectionError("down")] * len(QUERIES),
        "https://b/api": [_ok([NODE]) for _ in QUERIES],
    }
    fetcher = _Fetcher(answers)
    features = OsmGazetteer(fetcher, tmp_path, endpoints=("https://a/api", "https://b/api")).features(BOX)
    assert [f.ref for f in features] == ["osm:node/1"]
    for path in tmp_path.iterdir():
        assert json.loads(path.read_text("utf-8")) == [NODE]  # only the good answers were cached


def test_gazetteer_raises_when_every_endpoint_fails(tmp_path: Path) -> None:
    fetcher = _Fetcher({"https://a/api": [_ok([], remark="out of memory")], "https://b/api": [ConnectionError("down")]})
    with pytest.raises(ConnectionError, match="failed everywhere.*out of memory.*down"):
        OsmGazetteer(fetcher, tmp_path, endpoints=("https://a/api", "https://b/api")).features(BOX)
    assert list(tmp_path.iterdir()) == []


def test_grid_tiles_cover_a_box_with_fixed_cells() -> None:
    tiles = list(grid_tiles(BBox(135.65, 34.85, 135.80, 34.95)))
    assert [t.as_tuple() for t in tiles] == [
        (135.6, 34.8, 135.7, 34.9),
        (135.7, 34.8, 135.8, 34.9),
        (135.6, 34.9, 135.7, 35.0),
        (135.7, 34.9, 135.8, 35.0),
    ]
    assert [t.as_tuple() for t in grid_tiles(BOX)] == [BOX.as_tuple()]  # aligned edges add no extra cell


def test_gazetteer_queries_each_tile_and_keeps_only_features_in_the_box(tmp_path: Path) -> None:
    inside = {**NODE, "id": 10, "lat": 34.95, "lon": 135.72}
    outside = {**NODE, "id": 11, "lat": 34.95, "lon": 135.79}  # in the second tile, east of the box
    fetcher = _Fetcher({"https://a/api": [_ok([inside, outside]) for _ in range(2 * len(QUERIES))]})
    features = OsmGazetteer(fetcher, tmp_path, endpoints=("https://a/api",)).features(BBox(135.65, 34.9, 135.75, 35.0))
    assert len(fetcher.urls) == 2 * len(QUERIES)
    assert [f.ref for f in features] == ["osm:node/10"]


# One element per QUERIES clause, in order: the offline selection must take each of them.
_ONE_PER_CLAUSE: list[tuple[ElementType, dict[str, str]]] = [
    ("node", {"amenity": "place_of_worship"}),
    ("way", {"building": "shrine"}),
    ("node", {"historic": "castle"}),
    ("way", {"landuse": "cemetery"}),
    ("node", {"amenity": "grave_yard"}),
    ("node", {"amenity": "courthouse"}),
    ("node", {"office": "government"}),
    ("way", {"landuse": "quarry"}),
    ("way", {"man_made": "works"}),
    ("way", {"building": "industrial"}),
    ("node", {"power": "substation"}),
    ("node", {"railway": "halt"}),
    ("way", {"bridge": "yes", "name": "五条大橋"}),
    ("node", {"man_made": "bridge"}),
    ("way", {"tunnel": "yes", "name": "東山トンネル"}),
    ("node", {"natural": "saddle"}),
    ("way", {"waterway": "canal", "name": "琵琶湖疏水"}),
    ("node", {"waterway": "waterfall"}),
    ("way", {"leisure": "park"}),
    ("relation", {"landuse": "forest", "name": "醍醐山國有林"}),
]


def test_one_example_per_query_clause() -> None:
    assert len(_ONE_PER_CLAUSE) == sum(len(clauses) for clauses in QUERIES.values())


@pytest.mark.parametrize(("element_type", "tags"), _ONE_PER_CLAUSE)
def test_selected_takes_what_an_overpass_clause_selects(element_type: ElementType, tags: dict[str, str]) -> None:
    assert selected(element_type, tags)


@pytest.mark.parametrize(
    ("element_type", "tags"),
    [
        ("node", {"historic": "memorial"}),
        ("way", {"bridge": "yes"}),  # unnamed
        ("node", {"bridge": "yes", "name": "x"}),  # bridges and tunnels: ways only
        ("node", {"waterway": "river", "name": "鴨川"}),  # rivers: ways only
        ("way", {"landuse": "forest"}),  # unnamed
        ("way", {"highway": "primary", "name": "東大路通"}),
    ],
)
def test_selected_leaves_out_what_no_clause_selects(element_type: ElementType, tags: dict[str, str]) -> None:
    assert not selected(element_type, tags)


def test_combined_gazetteer_gives_every_sources_features_and_names_them_all() -> None:
    osm = FakeGazetteer([osm_feature(1, "東福寺", (135.77, 34.98))])
    other = FakeGazetteer([osm_feature(2, "某寺", (135.78, 34.98))])
    combined = CombinedGazetteer(osm, other)

    assert [f.ref for f in combined.features(BBox(135.7, 34.9, 135.8, 35.0))] == ["osm:node/1", "osm:node/2"]
    assert combined.source_version == "fake+fake"
