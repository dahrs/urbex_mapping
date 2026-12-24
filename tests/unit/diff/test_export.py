from __future__ import annotations

import json
from datetime import UTC, datetime

from PIL import Image

from urbex_mapping.contracts.map_diff import DiffEntry, MapDiff, ModernMatch
from urbex_mapping.diff.export import crop_data_uri, to_geojson, viewer_html, without_new_in_modern


def _entry(status: str, label: str | None, **changes: object) -> DiffEntry:
    fields: dict[str, object] = {
        "status": status,
        "highlight_priority": 1 if status == "missing_in_modern" else None,
        "lonlat": (135.8, 35.0),
        "poi_id": "p-1" if status != "new_in_modern" else None,
        "uncertainty_radius_m": 200.0,
        "label": label,
        "icon_class": "temple",
        "icon_group": "religious",
        "description": None,
        "review_status": "auto_accepted",
        "match_kind": None,
        "match": None,
        "nearest_same_kind_m": 900.0,
        "reason": None,
    }
    return DiffEntry.model_validate(fields | changes)


def _diff(*entries: DiffEntry) -> MapDiff:
    ring = [(135.7, 34.9), (135.9, 34.9), (135.9, 35.1), (135.7, 35.1), (135.7, 34.9)]
    return MapDiff(
        source_ref="test:sheet",
        title="京都近傍 7",
        edition_year=1931,
        asset_content_hash="h",
        georeference_content_hash="g",
        map_quality="ok",
        footprint_lonlat=ring,
        entries=list(entries),
        modern_source="test.osm.pbf",
        diffed_at=datetime(2026, 12, 22, tzinfo=UTC),
        stage_version="diff@test",
    )


def test_to_geojson_gives_the_footprint_polygon_and_one_flat_point_per_entry() -> None:
    match = ModernMatch(ref="osm:node/1", name="東福寺", distance_m=12.0)
    collection = to_geojson(
        [
            _diff(
                _entry("missing_in_modern", "鶴床午砲台", likely_osm_gap=True), _entry("matched", "東福寺", match=match)
            )
        ]
    )

    footprint, missing, matched = collection["features"]
    assert footprint["geometry"]["type"] == "Polygon" and footprint["properties"]["map_quality"] == "ok"
    assert footprint["geometry"]["coordinates"][0][0] == footprint["geometry"]["coordinates"][0][-1]
    assert missing["geometry"] == {"type": "Point", "coordinates": [135.8, 35.0]}  # lon, lat (spec §0)
    assert missing["properties"]["highlight_priority"] == 1 and missing["properties"]["source_ref"] == "test:sheet"
    assert matched["properties"]["match_name"] == "東福寺" and "match" not in matched["properties"]
    assert missing["properties"]["likely_osm_gap"] is True and matched["properties"]["likely_osm_gap"] is False
    json.dumps(collection)  # plain JSON all the way down


def test_without_new_in_modern_keeps_every_old_place() -> None:
    (diff,) = without_new_in_modern([_diff(_entry("missing_in_modern", "某寺"), _entry("new_in_modern", "新寺"))])
    assert [e.status for e in diff.entries] == ["missing_in_modern"]


def test_viewer_html_embeds_the_data_with_no_markup_from_labels() -> None:
    html = viewer_html(
        [_diff(_entry("missing_in_modern", "</script><b>x"))], {"test:sheet|p-1": "data:image/jpeg;base64,AA"}
    )
    assert "/*DATA*/null" not in html and "</script><b>x" not in html
    assert "\\u003c/script>\\u003cb>x" in html and "data:image/jpeg;base64,AA" in html


def test_crop_data_uri_is_an_inline_jpeg_even_at_the_page_edge() -> None:
    uri = crop_data_uri(Image.new("RGB", (300, 300), "white"), (5, 5))
    assert uri.startswith("data:image/jpeg;base64,")
