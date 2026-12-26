"""Today's OpenStreetMap features around a map, by kind: stage 3's gazetteer and stage 4's reference layer.

Fetched from the public Overpass API in a few small queries (one big union came back silently
truncated in spike 08: no ponds at all), each over one cell of a fixed 0.1° grid (one query over the
whole ~35 km Kyoto region failed with 502 on every attempt for industry, 2026-12-21). Each answer is
cached on disk by its exact query, so a cell is asked once whatever area it is asked for. Overpass
answers a runtime error or timeout with a partial result and a `remark`; such an answer is never
cached or used. Kinds (`OsmKind`) are what stage 2's `icon_class` is compared with.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal, Protocol
from urllib.parse import urlencode

from pydantic import BaseModel, ConfigDict

from urbex_mapping.common.geo import BBox
from urbex_mapping.common.http import Fetcher
from urbex_mapping.contracts.map_annotation import IconClass

log = logging.getLogger(__name__)

# Public Overpass instances, main one first. overpass-api.de's robots.txt disallows /api/ for every agent;
# that rule is read as aimed at crawlers (decision 2026-12-17), so it is used within its usage policy
# instead (well under 10,000 queries / 1 GB a day, one at a time): six queries per area, each cached for good.
# Callers pass a fetcher with obey_robots=False (cli/georef.py).
ENDPOINTS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
)
QUERY_TIMEOUT_S = 180
TILE_DEG = 0.1  # ~11 × 9 km at Kyoto's latitude

OsmKind = Literal[
    "temple",
    "shrine",
    "church",
    "tomb",
    "cemetery",
    "historic",
    "military",
    "school",
    "government",
    "police",
    "post_office",
    "hospital",
    "industrial",
    "mine",
    "power",
    "station",
    "bridge",
    "tunnel",
    "water",
    "waterway",
    "peak",
    "park",
    "forest",
    # A surveyed height (GSI's triangulation points, benchmarks, spot heights): matched only by its height, never
    # by kind — on a hilly sheet there is one every few hundred metres.
    "survey_point",
]

# Overpass clauses per query; each gets the bbox appended.
QUERIES: dict[str, tuple[str, ...]] = {
    "worship": ('nwr["amenity"="place_of_worship"]', 'nwr["building"~"^(temple|shrine|church)$"]'),
    "historic": ('nwr["historic"]["historic"!="memorial"]', 'nwr["landuse"="cemetery"]', 'nwr["amenity"="grave_yard"]'),
    "civic": (
        'nwr["amenity"~"^(school|university|college|kindergarten|townhall|police|post_office|hospital|clinic|prison|courthouse)$"]',
        'nwr["office"="government"]',
    ),
    "industry": (
        'nwr["landuse"~"^(military|industrial|quarry)$"]',
        'nwr["man_made"="works"]',
        'nwr["building"="industrial"]',
        'nwr["power"~"^(plant|substation)$"]',
    ),
    "transport": (
        'nwr["railway"~"^(station|halt)$"]',
        'way["bridge"]["name"]',
        'nwr["man_made"="bridge"]',
        'way["tunnel"]["name"]',
    ),
    "nature": (
        'nwr["natural"~"^(water|peak|saddle|spring)$"]',
        'way["waterway"~"^(river|stream|canal)$"]["name"]',
        'node["waterway"="waterfall"]',
        'nwr["leisure"="park"]',
        'nwr["landuse"="forest"]["name"]',
    ),
}

ElementType = Literal["node", "way", "relation"]
# Every key a QUERIES clause tests: a cheap first cut for readers of a whole extract (common/osm_extract.py).
QUERY_KEYS = (
    "amenity",
    "building",
    "historic",
    "landuse",
    "office",
    "man_made",
    "power",
    "railway",
    "bridge",
    "tunnel",
    "natural",
    "waterway",
    "leisure",
)
_CIVIC_AMENITIES = frozenset(
    "school university college kindergarten townhall police post_office hospital clinic prison courthouse".split()
)


def selected(element_type: ElementType, tags: dict[str, str]) -> bool:
    """Whether one of QUERIES selects this element: the same rules for an offline extract as for Overpass.
    Keep the two in step (test_osm checks one element per clause)."""
    get = tags.get
    historic = get("historic")
    named = "name" in tags
    return (
        get("amenity") in _CIVIC_AMENITIES | {"place_of_worship", "grave_yard"}
        or get("building") in ("temple", "shrine", "church", "industrial")
        or (historic is not None and historic != "memorial")
        or get("landuse") in ("cemetery", "military", "industrial", "quarry")
        or get("office") == "government"
        or get("man_made") in ("works", "bridge")
        or get("power") in ("plant", "substation")
        or get("railway") in ("station", "halt")
        or get("natural") in ("water", "peak", "saddle", "spring")
        or get("leisure") == "park"
        or (get("landuse") == "forest" and named)
        or (element_type == "way" and named and ("bridge" in tags or "tunnel" in tags))
        or (element_type == "way" and named and get("waterway") in ("river", "stream", "canal"))
        or (element_type == "node" and get("waterway") == "waterfall")
    )


_SIMPLE_KINDS: dict[tuple[str, str], OsmKind] = {
    ("landuse", "cemetery"): "cemetery",
    ("amenity", "grave_yard"): "cemetery",
    ("landuse", "military"): "military",
    ("landuse", "industrial"): "industrial",
    ("building", "industrial"): "industrial",
    ("man_made", "works"): "industrial",
    ("landuse", "quarry"): "mine",
    ("landuse", "forest"): "forest",
    ("amenity", "townhall"): "government",
    ("amenity", "prison"): "government",
    ("amenity", "courthouse"): "government",
    ("office", "government"): "government",
    ("amenity", "police"): "police",
    ("amenity", "post_office"): "post_office",
    ("amenity", "hospital"): "hospital",
    ("amenity", "clinic"): "hospital",
    ("man_made", "bridge"): "bridge",
    ("natural", "water"): "water",
    ("natural", "spring"): "water",
    ("natural", "peak"): "peak",
    ("natural", "saddle"): "peak",
    ("leisure", "park"): "park",
}
# Stage 2's icon_class → the OSM kinds that count as the same thing today (spec §4's category map). Classes
# with no entry (building, other, ...) have no reliable modern counterpart. Tombs, cemeteries and historic
# sites overlap: OSM maps imperial mausoleums as any of them.
KINDS_OF_ICON_CLASS: dict[IconClass, frozenset[OsmKind]] = {
    "temple": frozenset({"temple"}),
    "shrine": frozenset({"shrine"}),
    "church": frozenset({"church"}),
    "tomb": frozenset({"tomb", "cemetery", "historic"}),
    "cemetery": frozenset({"cemetery", "tomb"}),
    "castle_site": frozenset({"historic"}),
    "ruins": frozenset({"historic", "tomb"}),
    "monument": frozenset({"historic", "tomb"}),
    "military": frozenset({"military"}),
    "school": frozenset({"school"}),
    "government": frozenset({"government"}),
    "police": frozenset({"police"}),
    "post_office": frozenset({"post_office"}),
    "hospital": frozenset({"hospital"}),
    "factory": frozenset({"industrial"}),
    "mine": frozenset({"mine"}),
    "power_station": frozenset({"power"}),
    "station": frozenset({"station"}),
    "bridge": frozenset({"bridge"}),
    "tunnel": frozenset({"tunnel"}),
    "pond": frozenset({"water"}),
    "dam": frozenset({"water"}),
    "river": frozenset({"waterway", "water"}),
    "waterfall": frozenset({"waterway"}),
    "mountain": frozenset({"peak"}),
    "pass": frozenset({"peak"}),
    "park": frozenset({"park"}),
    "forest": frozenset({"forest"}),
}

_RELIGION_KIND: dict[str, OsmKind] = {"buddhist": "temple", "shinto": "shrine", "christian": "church"}


class OsmFeature(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ref: str  # osm:<type>/<id>
    name: str | None
    kinds: tuple[OsmKind, ...]
    lonlat: tuple[float, float]  # centre (spec §0: lon, lat)
    bounds: tuple[float, float, float, float]  # west, south, east, north; a point for nodes
    height_m: float | None = None  # a survey_point's surveyed height


def kinds_of(tags: dict[str, str]) -> set[OsmKind]:
    """The kinds an element counts as. A place of worship with no religion tag counts as temple and shrine."""
    kinds: set[OsmKind] = {kind for (key, value), kind in _SIMPLE_KINDS.items() if tags.get(key) == value}
    building = tags.get("building")
    if tags.get("amenity") == "place_of_worship" or building in ("temple", "shrine", "church"):
        religion = tags.get("religion")
        if religion in _RELIGION_KIND:
            kinds.add(_RELIGION_KIND[religion])
        elif building in ("temple", "shrine", "church"):
            kinds.add(_RELIGION_KIND[{"temple": "buddhist", "shrine": "shinto", "church": "christian"}[building]])
        else:
            kinds |= {"temple", "shrine"}
    historic = tags.get("historic")
    if historic and historic != "memorial":
        kinds.add("historic")
        if historic in ("tomb", "archaeological_site"):
            kinds.add("tomb")
        if historic == "wayside_shrine":
            kinds |= {"temple", "shrine"}
    if tags.get("amenity") in ("school", "university", "college", "kindergarten"):
        kinds.add("school")
    if tags.get("power") in ("plant", "substation"):
        kinds.add("power")
    if tags.get("railway") in ("station", "halt"):
        kinds.add("station")
    if tags.get("bridge", "no") != "no":
        kinds.add("bridge")
    if tags.get("tunnel", "no") != "no":
        kinds.add("tunnel")
    if tags.get("waterway") in ("river", "stream", "canal", "waterfall"):
        kinds.add("waterway")
    return kinds


def parse_elements(elements: list[dict[str, Any]]) -> list[OsmFeature]:
    """Overpass `out tags bb` elements → features; elements with no kind or no position are dropped.

    Nodes carry lat/lon; ways and relations only their bounds (Overpass's "center" and "bb" modes exclude
    each other), so their position is the bounds' centre.
    """
    features = []
    for element in elements:
        tags: dict[str, str] = element.get("tags", {})
        kinds = kinds_of(tags)
        b = element.get("bounds")
        if not kinds or ("lat" not in element and not b):  # a relation whose members fell outside the answer
            continue
        if b:
            bounds = (float(b["minlon"]), float(b["minlat"]), float(b["maxlon"]), float(b["maxlat"]))
            lon, lat = (bounds[0] + bounds[2]) / 2, (bounds[1] + bounds[3]) / 2
        else:
            lon, lat = float(element["lon"]), float(element["lat"])
            bounds = (lon, lat, lon, lat)
        features.append(
            OsmFeature(
                ref=f"osm:{element['type']}/{element['id']}",
                name=tags.get("name"),
                kinds=tuple(sorted(kinds)),
                lonlat=(lon, lat),
                bounds=bounds,
            )
        )
    return features


class Gazetteer(Protocol):
    """Today's features by area: Overpass (`OsmGazetteer`) or an extract (`osm_extract.OsmExtractGazetteer`)."""

    @property
    def source_version(self) -> str:
        """Names the data (e.g. an extract's file), so a new one re-runs the stages that read it."""
        ...

    def features(self, bbox: BBox) -> list[OsmFeature]: ...


class OsmGazetteer:
    def __init__(self, fetcher: Fetcher, cache_dir: Path, *, endpoints: tuple[str, ...] = ENDPOINTS) -> None:
        self._fetcher = fetcher
        self._cache_dir = cache_dir
        self._endpoints = endpoints

    @property
    def source_version(self) -> str:
        """Live data: answers drift with OSM edits, so only the source is named."""
        return "overpass"

    def features(self, bbox: BBox) -> list[OsmFeature]:
        """Every feature of a known kind in `bbox`, each once (queries overlap)."""
        elements: dict[str, dict[str, Any]] = {}
        for tile in grid_tiles(bbox):
            for name, clauses in QUERIES.items():
                for element in self._elements(name, clauses, tile):
                    elements[f"{element['type']}/{element['id']}"] = element
        features = [f for f in parse_elements(list(elements.values())) if touches(f.bounds, bbox)]
        log.info("osm: %d features in %s", len(features), bbox.as_tuple())
        return features

    def _elements(self, name: str, clauses: tuple[str, ...], bbox: BBox) -> list[dict[str, Any]]:
        bb = f"{bbox.south:.5f},{bbox.west:.5f},{bbox.north:.5f},{bbox.east:.5f}"  # Overpass order: s,w,n,e
        body = "".join(f"{clause}({bb});" for clause in clauses)
        query = f"[out:json][timeout:{QUERY_TIMEOUT_S}];({body});out tags bb;"
        path = self._cache_dir / f"{name}-{hashlib.sha256(query.encode()).hexdigest()[:16]}.json"
        if path.exists():
            cached: list[dict[str, Any]] = json.loads(path.read_text("utf-8"))
            return cached
        failures = []
        for endpoint in self._endpoints:
            try:
                response = self._fetcher.get(f"{endpoint}?{urlencode({'data': query})}").expect_ok()
                answer: dict[str, Any] = json.loads(response.body)
            except (ConnectionError, ValueError) as err:  # busy server: 5xx after retries, an HTML error page
                log.warning("osm: %s query failed on %s: %s", name, endpoint, err)
                failures.append(f"{endpoint}: {err}")
                continue
            if answer.get("remark"):
                log.warning("osm: %s query partial on %s: %s", name, endpoint, answer["remark"])
                failures.append(f"{endpoint}: partial ({answer['remark']})")
                continue
            elements: list[dict[str, Any]] = answer["elements"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(elements, ensure_ascii=False), "utf-8")
            return elements
        raise ConnectionError(f"Overpass {name} query failed everywhere: {'; '.join(failures)}")


def grid_tiles(bbox: BBox) -> Iterator[BBox]:
    """The cells of the fixed TILE_DEG grid that overlap `bbox`, west to east then south to north."""

    def cells(low: float, high: float) -> range:
        # The epsilon keeps 135.7 / 0.1 = 1356.9999… on the right cell.
        return range(math.floor(low / TILE_DEG + 1e-9), math.ceil(high / TILE_DEG - 1e-9))

    for row in cells(bbox.south, bbox.north):
        for col in cells(bbox.west, bbox.east):
            yield BBox(
                round(col * TILE_DEG, 6),
                round(row * TILE_DEG, 6),
                round((col + 1) * TILE_DEG, 6),
                round((row + 1) * TILE_DEG, 6),
            )


def touches(bounds: tuple[float, float, float, float], bbox: BBox) -> bool:
    west, south, east, north = bounds
    return west <= bbox.east and bbox.west <= east and south <= bbox.north and bbox.south <= north


class CombinedGazetteer:
    """Several modern sources as one: every source's features (e.g. OSM's, then GSI's)."""

    def __init__(self, *gazetteers: Gazetteer) -> None:
        self._gazetteers = gazetteers

    @property
    def source_version(self) -> str:
        return "+".join(g.source_version for g in self._gazetteers)

    def features(self, bbox: BBox) -> list[OsmFeature]:
        return [f for g in self._gazetteers for f in g.features(bbox)]
