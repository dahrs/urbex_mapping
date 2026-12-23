from __future__ import annotations

from pathlib import Path

import pytest

from urbex_mapping.common.geo import BBox
from urbex_mapping.common.osm_extract import OsmExtractGazetteer, read_elements

# A tiny synthetic extract (OSM XML; pyosmium reads it like a .pbf). Nodes 1–4 outline a pond relation,
# 5–6 a named bridge, 7 a temple, 8 a memorial (not selected), 9 a far-away shrine, 10 an untagged node.
_XML = """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6" generator="test">
  <node id="1" version="1" lat="34.950" lon="135.800"/>
  <node id="2" version="1" lat="34.950" lon="135.810"/>
  <node id="3" version="1" lat="34.960" lon="135.810"/>
  <node id="4" version="1" lat="34.960" lon="135.800"/>
  <node id="5" version="1" lat="34.940" lon="135.780"/>
  <node id="6" version="1" lat="34.942" lon="135.786"/>
  <node id="7" version="1" lat="34.930" lon="135.770">
    <tag k="amenity" v="place_of_worship"/><tag k="religion" v="buddhist"/><tag k="name" v="東福寺"/>
  </node>
  <node id="8" version="1" lat="34.931" lon="135.771"><tag k="historic" v="memorial"/></node>
  <node id="9" version="1" lat="35.500" lon="136.500">
    <tag k="amenity" v="place_of_worship"/><tag k="religion" v="shinto"/><tag k="name" v="遠社"/>
  </node>
  <node id="10" version="1" lat="34.932" lon="135.772"/>
  <way id="20" version="1"><nd ref="1"/><nd ref="2"/><nd ref="3"/><nd ref="4"/><nd ref="1"/></way>
  <way id="21" version="1">
    <nd ref="5"/><nd ref="6"/><tag k="bridge" v="yes"/><tag k="highway" v="primary"/><tag k="name" v="五条大橋"/>
  </way>
  <way id="22" version="1"><nd ref="5"/><nd ref="6"/><tag k="bridge" v="yes"/><tag k="highway" v="path"/></way>
  <relation id="30" version="1">
    <member type="way" ref="20" role="outer"/>
    <tag k="type" v="multipolygon"/><tag k="natural" v="water"/><tag k="name" v="木幡池"/>
  </relation>
</osm>
"""
KYOTO = BBox(135.6, 34.8, 136.0, 35.15)


@pytest.fixture
def extract(tmp_path: Path) -> Path:
    path = tmp_path / "osm" / "test-261221.osm"
    path.parent.mkdir()
    path.write_text(_XML, "utf-8")
    return path


def test_read_elements_selects_like_the_overpass_queries_with_overpass_shapes(extract: Path) -> None:
    elements = {f"{e['type']}/{e['id']}": e for e in read_elements(extract)}

    assert sorted(elements) == ["node/7", "node/9", "relation/30", "way/21"]  # no memorial, unnamed bridge, bare way
    assert elements["node/7"]["lat"] == pytest.approx(34.93) and elements["node/7"]["tags"]["name"] == "東福寺"
    bridge = elements["way/21"]["bounds"]
    assert (bridge["minlon"], bridge["minlat"], bridge["maxlon"], bridge["maxlat"]) == pytest.approx(
        (135.78, 34.94, 135.786, 34.942)
    )
    pond = elements["relation/30"]["bounds"]
    assert (pond["minlon"], pond["maxlat"]) == pytest.approx((135.80, 34.96))


def test_extract_gazetteer_filters_by_area_and_indexes_the_extract_once(extract: Path) -> None:
    gazetteer = OsmExtractGazetteer(extract)
    found = gazetteer.features(KYOTO)

    assert sorted(f.ref for f in found) == ["osm:node/7", "osm:relation/30", "osm:way/21"]
    pond = next(f for f in found if f.ref == "osm:relation/30")
    assert pond.kinds == ("water",) and pond.lonlat == pytest.approx((135.805, 34.955))
    assert gazetteer.index_path.exists()

    extract.write_text(_XML.replace("東福寺", "changed"), "utf-8")  # the index, not the extract, is read now
    again = OsmExtractGazetteer(extract).features(KYOTO)
    assert [f.name for f in again if f.ref == "osm:node/7"] == ["東福寺"]


def test_extract_gazetteer_names_its_dated_file_as_the_source_version(extract: Path) -> None:
    assert OsmExtractGazetteer(extract).source_version == "test-261221.osm"


def test_extract_gazetteer_without_the_file_says_where_to_get_it(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError, match="geofabrik"):
        OsmExtractGazetteer(tmp_path / "missing.osm.pbf")
