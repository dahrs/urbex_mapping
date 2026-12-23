"""MapDiff → GeoJSON (spec §4: loadable in QGIS or any web map, no project viewer needed) and the review page."""

from __future__ import annotations

import base64
import io
import json
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from urbex_mapping.contracts.map_diff import DiffEntry, MapDiff

_TEMPLATE = Path(__file__).resolve().parent / "viewer.html"
CROP_PX = 280  # page pixels around a place (~590 m on a 1:25,000 sheet at half size)
CROP_OUT_PX = 220


def to_geojson(diffs: list[MapDiff]) -> dict[str, Any]:
    """One FeatureCollection: each map's footprint (a Polygon) and each entry (a Point), flat properties."""
    features: list[dict[str, Any]] = []
    for diff in diffs:
        if diff.footprint_lonlat:
            features.append(
                {
                    "type": "Feature",
                    "geometry": {"type": "Polygon", "coordinates": [[list(p) for p in diff.footprint_lonlat]]},
                    "properties": {
                        "kind": "footprint",
                        "source_ref": diff.source_ref,
                        "title": diff.title,
                        "edition_year": diff.edition_year,
                        "map_quality": diff.map_quality,
                    },
                }
            )
        features += [_point(diff, entry) for entry in diff.entries]
    return {"type": "FeatureCollection", "features": features}


def _point(diff: MapDiff, entry: DiffEntry) -> dict[str, Any]:
    properties: dict[str, Any] = {"kind": "entry", "source_ref": diff.source_ref, "edition_year": diff.edition_year}
    properties |= entry.model_dump(exclude={"lonlat", "match"})
    if entry.match is not None:
        properties |= {f"match_{k}": v for k, v in entry.match.model_dump().items()}
    return {
        "type": "Feature",
        "geometry": {"type": "Point", "coordinates": list(entry.lonlat)},
        "properties": properties,
    }


def crop_data_uri(page: Image.Image, xy: tuple[int, int]) -> str:
    """The old sheet around a place, its spot circled, as an inline JPEG."""
    half = CROP_PX // 2
    x, y = xy
    crop = page.crop((x - half, y - half, x + half, y + half)).convert("RGB")
    crop = crop.resize((CROP_OUT_PX, CROP_OUT_PX), Image.Resampling.LANCZOS)
    r, c = 16, CROP_OUT_PX // 2
    ImageDraw.Draw(crop).ellipse((c - r, c - r, c + r, c + r), outline=(200, 30, 30), width=3)
    buffer = io.BytesIO()
    crop.save(buffer, "JPEG", quality=78)
    return "data:image/jpeg;base64," + base64.b64encode(buffer.getvalue()).decode()


def without_new_in_modern(diffs: list[MapDiff]) -> list[MapDiff]:
    """The diffs without their new_in_modern entries: ~2,000 a sheet (every temple, school and bridge today), kept
    in the per-map files, left out of the all-maps file and the review page, which are about what was lost."""
    return [d.model_copy(update={"entries": [e for e in d.entries if e.status != "new_in_modern"]}) for d in diffs]


def viewer_html(diffs: list[MapDiff], crops: dict[str, str]) -> str:
    """A self-contained page (Leaflet + OSM tiles): every map's old places, the missing ones listed with a crop of
    the old sheet. `crops[f"{source_ref}|{poi_id}"]` = data URI."""
    data = {"geojson": to_geojson(without_new_in_modern(diffs)), "crops": crops}
    payload = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return _TEMPLATE.read_text("utf-8").replace("/*DATA*/null", payload)
