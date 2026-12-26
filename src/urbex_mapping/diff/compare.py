"""Each warped POI against today's OpenStreetMap features (spec §4), as previewed in spike 08.

In order, a POI is:
- control_point: stage 3 fitted the map to it, so it proves nothing either way;
- unclear when it lies outside the map frame (the sheet's printed legend and margin notes are not places);
- matched by name: a feature of the same name (`common.cjk.name_matches`; a contained name only of the same kind)
  within 2 × its radius — the radius covers the fit's error, a name match may also sit a label's offset away;
- matched by height: a mountain or pass with a printed height (a triangulation point △ or spot height ・ with its
  figure) and a surveyed point of today's (GSI's) within its radius, capped at HEIGHT_MAX_RADIUS_M, whose height
  agrees to HEIGHT_TOLERANCE_M. Measured on the 10 Kyoto-area sheets: 76 of 294 missing mountains with a height
  matched, 1 with every place moved 3 km (chance). The cap is above every radius of an `ok` fit (≤ 553 m); at a
  poor fit's ~3.3 km radius a point of the same height turned up by chance 26 times in 30. The height is read
  from stage 2's symbol or description, which hold it as text;
- unclear: its class has no modern counterpart (`common.osm.KINDS_OF_ICON_CLASS`: buildings, "other", ...), or it
  has neither a label nor a symbol to go on;
- matched by kind: a feature of a corresponding kind within its radius (weak evidence in a dense city). On an `ok`
  fit, a building or site (priority 1) matched only beyond WEAK_MATCH_FRACTION of its radius is a `weak_match`,
  worth a look as possibly lost: a survivor tends to lie near its old position, a chance neighbour anywhere in the
  circle. Measured on 433 temples/shrines of 8 sheets (every place moved 3 km for chance): ~4 % of kind matches
  in the inner quarter of the radius are chance, ~30 % in the outer half. Shrinking the radius instead would
  surface ~18 of the ~46 hidden losses at half the radius but call ~70 survivors missing;
- missing_in_modern: none, with a priority by kind of place — lost buildings and sites (1) before transport (2)
  before terrain (3), most of whose "losses" are OSM gaps (spike 08: 31 peaks mapped vs ~90 on the sheet).
  Flagged `likely_osm_gap` where OSM (not GSI) is sparse around it (fewer than SPARSE_MAPPED features of a mapped
  kind within 1 km): on rural sheets most "missing" shrines and temples are unmapped, not lost. Measured on the
  10 Kyoto-area sheets: around missing places, a median of 95–147 such features in town, 13–25 on rural sheets.

A missing claim is made only from an `ok` fit (spec §3); otherwise it becomes unclear, saying why. OSM features
of a corresponding kind inside the map's footprint that no POI matched are new_in_modern (spec §4: only mapped
categories, so shops and bus stops never count). A second source's features (GSI's symbols, `common.gsi`) match
like OSM's but are never new_in_modern (they would repeat OSM's) and don't count towards `likely_osm_gap`.

Distances are from the POI to a feature's extent (0 inside it): a temple's grounds count as the temple.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from urbex_mapping.common.cjk import legible_count, name_matches
from urbex_mapping.common.osm import KINDS_OF_ICON_CLASS, OsmFeature, OsmKind
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap, LonLat
from urbex_mapping.contracts.map_annotation import ICON_GROUPS, IconGroup, MapAnnotation, POICandidate
from urbex_mapping.contracts.map_diff import DiffEntry, ModernMatch, Priority

NAME_RADIUS_FACTOR = 2.0
MIN_LEGIBLE = 2  # one legible character names far too many places
PRIORITY_OF_GROUP: dict[IconGroup, Priority] = {
    "religious": 1,
    "burial": 1,
    "historic": 1,
    "military": 1,
    "civic": 1,
    "industry": 1,
    "transport": 2,
    "water": 3,
    "coast": 3,
    "landform": 3,
    "land_cover": 3,
    "other": 3,
}
MAPPED_KINDS: frozenset[OsmKind] = frozenset().union(*KINDS_OF_ICON_CLASS.values())
OSM_REF = "osm:"
DENSITY_RADIUS_M = 1000.0
SPARSE_MAPPED = 30
WEAK_MATCH_FRACTION = 0.5
HEIGHT_KINDS: frozenset[OsmKind] = frozenset({"peak"})  # POIs of these kinds may match a survey point by height
HEIGHT_TOLERANCE_M = 5.0
HEIGHT_MAX_RADIUS_M = 600.0
# A figure such as 451.8; not part of a longer number, nor one with an illegible digit (21?.?). One digit is
# a count in a description ("2 tracks"), not a height.
_HEIGHT = re.compile(r"(?<![\d.?])\d{2,4}(?:\.\d{1,2})?(?![\d.?])")


@dataclass(frozen=True)
class ModernLayer:
    """Today's features in one local metric frame, for vectorised distances."""

    features: list[OsmFeature]
    projection: LocalProjection
    box_m: npt.NDArray[np.float64]  # (n, 4): min x, min y, max x, max y in metres
    mapped: npt.NDArray[np.bool_]  # (n,): of a kind some icon class corresponds to
    osm: npt.NDArray[np.bool_]  # (n,): from OSM (not a second source such as GSI)

    @classmethod
    def build(cls, features: list[OsmFeature], projection: LocalProjection) -> ModernLayer:
        box = np.array(
            [
                (*projection.to_m(f.bounds[0], f.bounds[1]), *projection.to_m(f.bounds[2], f.bounds[3]))
                for f in features
            ],
            dtype=float,
        ).reshape(-1, 4)
        mapped = np.array([bool(MAPPED_KINDS & set(f.kinds)) for f in features], dtype=bool)
        osm = np.array([f.ref.startswith(OSM_REF) for f in features], dtype=bool)
        return cls(features, projection, box, mapped, osm)

    def distances_m(self, lonlat: LonLat) -> npt.NDArray[np.float64]:
        x, y = self.projection.to_m(*lonlat)
        dx = np.maximum.reduce([self.box_m[:, 0] - x, np.zeros(len(self.features)), x - self.box_m[:, 2]])
        dy = np.maximum.reduce([self.box_m[:, 1] - y, np.zeros(len(self.features)), y - self.box_m[:, 3]])
        distances: npt.NDArray[np.float64] = np.hypot(dx, dy)
        return distances


def compare_map(
    annotation: MapAnnotation,
    georeferenced: GeoreferencedMap,
    layer: ModernLayer,
    footprint: list[LonLat],
    in_frame: Callable[[tuple[int, int]], bool] | None = None,
) -> list[DiffEntry]:
    """Every warped POI's entry, then the new_in_modern features inside `footprint`. `in_frame(pixel_xy)`: whether
    a POI lies inside the map frame (None: unknown, every POI counts as inside)."""
    pois = {p.poi_id: p for p in annotation.pois}
    controls = {cp.from_poi_id: cp for cp in georeferenced.control_points if cp.from_poi_id}
    used: set[str] = {cp.modern_ref for cp in georeferenced.control_points if cp.modern_ref}
    entries = []
    for warped in georeferenced.pois_modern:
        poi = pois[warped.poi_id]
        distances = layer.distances_m(warped.lonlat)
        kinds = KINDS_OF_ICON_CLASS.get(poi.icon_class, frozenset())
        same_kind = [i for i, f in enumerate(layer.features) if kinds & set(f.kinds)]
        nearest_kind = min(same_kind, key=lambda i: distances[i], default=None)
        base = {
            "lonlat": warped.lonlat,
            "poi_id": poi.poi_id,
            "uncertainty_radius_m": warped.uncertainty_radius_m,
            "label": poi.label_text,
            "icon_class": poi.icon_class,
            "icon_group": ICON_GROUPS[poi.icon_class],
            "description": poi.description,
            "review_status": poi.review_status,
            "nearest_same_kind_m": None if nearest_kind is None else round(float(distances[nearest_kind]), 1),
        }
        control = controls.get(poi.poi_id)
        named = _named_match(poi, layer, distances, NAME_RADIUS_FACTOR * warped.uncertainty_radius_m)
        if control is not None:
            match = ModernMatch(
                ref=control.modern_ref or "",
                name=control.modern_name,
                distance_m=round(_metres(layer.projection, warped.lonlat, control.modern_lonlat), 1),
            )
            entries.append(_entry(base, "control_point", match=match))
        elif in_frame is not None and not in_frame(poi.pixel_xy):
            entries.append(_entry(base, "unclear", reason="outside the map frame (legend or margin)"))
        elif named is not None:
            used.add(layer.features[named].ref)
            entries.append(_entry(base, "matched", match_kind="name", match=_match(layer, named, distances)))
        elif (surveyed := _height_match(poi, kinds, layer, distances, warped.uncertainty_radius_m)) is not None:
            entries.append(_entry(base, "matched", match_kind="height", match=_match(layer, surveyed, distances)))
        elif not kinds:
            entries.append(_entry(base, "unclear", reason=f"no modern counterpart for {poi.icon_class}"))
        elif poi.label_text is None and poi.symbol is None:
            entries.append(_entry(base, "unclear", reason="neither a label nor a symbol to compare"))
        elif nearest_kind is not None and distances[nearest_kind] <= warped.uncertainty_radius_m:
            used.add(layer.features[nearest_kind].ref)
            weak = (
                georeferenced.quality == "ok"
                and PRIORITY_OF_GROUP[ICON_GROUPS[poi.icon_class]] == 1
                and distances[nearest_kind] > WEAK_MATCH_FRACTION * warped.uncertainty_radius_m
            )
            match = _match(layer, nearest_kind, distances)
            entries.append(_entry(base | {"weak_match": bool(weak)}, "matched", match_kind="kind", match=match))
        elif georeferenced.quality != "ok":
            reason = f"map {georeferenced.quality}: no missing claims (spec §3)"
            entries.append(_entry(base, "unclear", reason=reason))
        else:
            priority = PRIORITY_OF_GROUP[ICON_GROUPS[poi.icon_class]]
            nearby = int(np.count_nonzero(layer.mapped & layer.osm & (distances <= DENSITY_RADIUS_M)))
            entries.append(
                _entry(
                    base | {"mapped_within_1km": nearby, "likely_osm_gap": nearby < SPARSE_MAPPED},
                    "missing_in_modern",
                    priority=priority,
                )
            )
    entries += _new_in_modern(layer, footprint, used)
    return entries


def _named_match(
    poi: POICandidate, layer: ModernLayer, distances: npt.NDArray[np.float64], within_m: float
) -> int | None:
    label = poi.label_text
    if label is None or legible_count(label) < MIN_LEGIBLE:
        return None
    kinds = KINDS_OF_ICON_CLASS.get(poi.icon_class, frozenset())
    near = [int(i) for i in np.nonzero(distances <= within_m)[0]]
    found = [
        i
        for i in near
        if layer.features[i].name
        and name_matches(label, layer.features[i].name or "", same_kind=bool(kinds & set(layer.features[i].kinds)))
    ]
    return min(found, key=lambda i: distances[i], default=None)


def printed_height_m(poi: POICandidate) -> float | None:
    """The height printed beside a mountain's symbol, as stage 2 wrote it into the symbol or description."""
    for text in (poi.symbol, poi.description):
        if figure := _HEIGHT.search(text or ""):
            return float(figure.group())
    return None


def _height_match(
    poi: POICandidate,
    kinds: frozenset[OsmKind],
    layer: ModernLayer,
    distances: npt.NDArray[np.float64],
    within_m: float,
) -> int | None:
    height = printed_height_m(poi) if kinds & HEIGHT_KINDS else None
    if height is None:
        return None
    found = [
        i
        for i in np.nonzero(distances <= min(within_m, HEIGHT_MAX_RADIUS_M))[0]
        if (h := layer.features[int(i)].height_m) is not None and abs(h - height) <= HEIGHT_TOLERANCE_M
    ]
    return min((int(i) for i in found), key=lambda i: distances[i], default=None)


def _new_in_modern(layer: ModernLayer, footprint: list[LonLat], used: set[str]) -> list[DiffEntry]:
    if len(footprint) < 4:
        return []
    ring = np.array([layer.projection.to_m(*p) for p in footprint])
    entries = []
    for feature in layer.features:
        if feature.ref in used or not feature.ref.startswith(OSM_REF) or not MAPPED_KINDS & set(feature.kinds):
            continue
        if not inside_ring(ring, layer.projection.to_m(*feature.lonlat)):
            continue
        entries.append(
            DiffEntry(
                status="new_in_modern",
                highlight_priority=None,
                lonlat=feature.lonlat,
                poi_id=None,
                uncertainty_radius_m=None,
                label=feature.name,
                icon_class=None,
                icon_group=None,
                description=None,
                review_status=None,
                match_kind=None,
                match=ModernMatch(ref=feature.ref, name=feature.name, distance_m=0.0),
                nearest_same_kind_m=None,
                reason=", ".join(feature.kinds),
            )
        )
    return entries


def _entry(
    base: dict[str, object],
    status: str,
    *,
    priority: Priority | None = None,
    match_kind: str | None = None,
    match: ModernMatch | None = None,
    reason: str | None = None,
) -> DiffEntry:
    return DiffEntry.model_validate(
        {
            **base,
            "status": status,
            "highlight_priority": priority,
            "match_kind": match_kind,
            "match": match,
            "reason": reason,
        }
    )


def _match(layer: ModernLayer, i: int, distances: npt.NDArray[np.float64]) -> ModernMatch:
    feature = layer.features[i]
    return ModernMatch(
        ref=feature.ref, name=feature.name, distance_m=round(float(distances[i]), 1), height_m=feature.height_m
    )


def _metres(projection: LocalProjection, a: LonLat, b: LonLat) -> float:
    (ax, ay), (bx, by) = projection.to_m(*a), projection.to_m(*b)
    return float(np.hypot(ax - bx, ay - by))


def inside_ring(ring: npt.NDArray[np.float64], point: tuple[float, float]) -> bool:
    """Even-odd rule; `ring` closed (first point repeated last)."""
    x, y = point
    inside = False
    for (x1, y1), (x2, y2) in zip(ring[:-1], ring[1:], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            inside = not inside
    return inside
