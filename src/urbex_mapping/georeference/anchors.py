"""Candidate anchors: stage 2 names matched to today's named features (ROADMAP stage 3 plan, step 2).

A name only *proposes* a control point; `fit.ransac` accepts it when it agrees geometrically with the
others. Names are compared by `common.cjk.name_matches` (old and new character forms, "?" wildcards, a
contained name only for a feature of the POI's kind).
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from urbex_mapping.common.cjk import MIN_CONTAINED, legible_count, name_key, name_matches
from urbex_mapping.common.osm import KINDS_OF_ICON_CLASS, OsmFeature
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.map_annotation import ILLEGIBLE_CHAR, POICandidate

MIN_LEGIBLE = 2  # one legible character matches far too many names
# OSM often maps one site several times (a temple's grounds and its main hall): one candidate per site.
SAME_SITE_M = 150.0


@dataclass(frozen=True)
class Candidate:
    x_m: float
    y_m: float
    feature: OsmFeature


@dataclass(frozen=True)
class Place:
    poi: POICandidate
    candidates: tuple[Candidate, ...]

    @property
    def unique(self) -> bool:
        """Only unique names may seed a fit: a repeated name (three 八幡神社) seeds wrong fits (spike 07)."""
        return len(self.candidates) == 1


def is_anchor_label(poi: POICandidate) -> bool:
    """Accepted POIs with enough legible characters to be looked up (plan step 2)."""
    label = poi.label_text
    return poi.review_status == "auto_accepted" and label is not None and legible_count(label) >= MIN_LEGIBLE


def find_candidates(pois: list[POICandidate], features: list[OsmFeature], projection: LocalProjection) -> list[Place]:
    """Each anchor-able POI with the named features it matches; POIs that match nothing are left out."""
    named = [f for f in features if f.name]
    by_first: dict[str, list[OsmFeature]] = {}
    for feature in named:
        by_first.setdefault(name_key(feature.name or "")[:1], []).append(feature)
    places = []
    for poi in pois:
        if not is_anchor_label(poi):
            continue
        label = poi.label_text or ""
        key = name_key(label)
        # Equality needs the same first character; containment and a leading "?" can start anywhere.
        pool = named if key[0] == ILLEGIBLE_CHAR or len(key) >= MIN_CONTAINED else by_first.get(key[0], [])
        kinds = KINDS_OF_ICON_CLASS.get(poi.icon_class, frozenset())
        candidates: list[Candidate] = []
        for feature in pool:
            if not name_matches(label, feature.name or "", same_kind=bool(kinds & set(feature.kinds))):
                continue
            x, y = projection.to_m(*feature.lonlat)
            if all(math.dist((x, y), (c.x_m, c.y_m)) > SAME_SITE_M for c in candidates):
                candidates.append(Candidate(x, y, feature))
        if candidates:
            places.append(Place(poi, tuple(candidates)))
    return places
