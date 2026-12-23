"""Stage 3's gazetteer from a Geofabrik extract (`data/osm/<region>-<yymmdd>.osm.pbf`), read on the Pi.

The public Overpass instances were at capacity or down for days (2026-12-17 to 12-22), so an extract
downloaded once replaces them: no rate limits, and a fixed dated file gives the same answer on every
re-run. The selection is the same as the Overpass queries (`osm.selected`, `osm.kinds_of`), and the
elements are shaped like Overpass's `out tags bb` answer, so `osm.parse_elements` reads both.

The whole extract is scanned once (minutes for Kansai) into `<extract>.<queries hash>.features.json`
next to it; later calls only filter that index by area. Relations count only as multipolygon areas
(lakes, large precincts): 4 of 297 features on spike 07's sheet.
"""

from __future__ import annotations

import hashlib
import json
import logging
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import osmium
import osmium.filter
import osmium.osm

from urbex_mapping.common.geo import BBox
from urbex_mapping.common.osm import QUERIES, QUERY_KEYS, OsmFeature, parse_elements, selected, touches

log = logging.getLogger(__name__)


class OsmExtractGazetteer:
    def __init__(self, extract: Path) -> None:
        if not extract.is_file():
            raise FileNotFoundError(
                f"OSM extract {extract} not found: download it from download.geofabrik.de (README, stage 3)"
            )
        self._extract = extract
        self._features: list[OsmFeature] | None = None

    @property
    def source_version(self) -> str:
        return self._extract.name  # dated: kansai-261221.osm.pbf

    @property
    def index_path(self) -> Path:
        queries = hashlib.sha256(repr(sorted(QUERIES.items())).encode()).hexdigest()[:8]
        return self._extract.with_name(f"{self._extract.name}.{queries}.features.json")

    def features(self, bbox: BBox) -> list[OsmFeature]:
        found = [f for f in self._all() if touches(f.bounds, bbox)]
        log.info("osm extract: %d features in %s", len(found), bbox.as_tuple())
        return found

    def _all(self) -> list[OsmFeature]:
        if self._features is None:
            path = self.index_path
            if not path.exists():
                log.info("osm extract: indexing %s (once)", self._extract)
                features = parse_elements(list(read_elements(self._extract)))
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps([f.model_dump() for f in features], ensure_ascii=False), "utf-8")
                tmp.replace(path)
            raw: list[dict[str, Any]] = json.loads(path.read_text("utf-8"))
            self._features = [OsmFeature.model_validate(f) for f in raw]
        return self._features


def read_elements(extract: Path) -> Iterable[dict[str, Any]]:
    """Every element the Overpass queries would select, as Overpass-shaped dicts (nodes with lat/lon,
    ways and multipolygon relations with `bounds`)."""
    processor = (
        osmium.FileProcessor(str(extract))
        .with_locations()
        .with_areas()
        .with_filter(osmium.filter.KeyFilter(*QUERY_KEYS))
    )
    for obj in processor:
        tags = {tag.k: tag.v for tag in obj.tags}
        if isinstance(obj, osmium.osm.Node):
            if selected("node", tags) and obj.location.valid():
                yield {"type": "node", "id": obj.id, "lat": obj.location.lat, "lon": obj.location.lon, "tags": tags}
        elif isinstance(obj, osmium.osm.Way):
            if selected("way", tags):
                bounds = _bounds(n.location for n in obj.nodes)
                if bounds is not None:
                    yield {"type": "way", "id": obj.id, "bounds": bounds, "tags": tags}
        elif isinstance(obj, osmium.osm.Area) and not obj.from_way():
            if selected("relation", tags):
                bounds = _bounds(n.location for ring in obj.outer_rings() for n in ring)
                if bounds is not None:
                    yield {"type": "relation", "id": obj.orig_id(), "bounds": bounds, "tags": tags}


def _bounds(locations: Iterable[osmium.osm.Location]) -> dict[str, float] | None:
    points = [(loc.lon, loc.lat) for loc in locations if loc.valid()]
    if not points:
        return None
    lons, lats = [p[0] for p in points], [p[1] for p in points]
    return {"minlon": min(lons), "minlat": min(lats), "maxlon": max(lons), "maxlat": max(lats)}
