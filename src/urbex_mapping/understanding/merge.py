"""Detections from all crops and passes → one POICandidate per place, with cross-check confidence (spec §2).

Two detections are linked when they're within `radius_px` and agree on label (`readings_agree`: old/new
character forms and "?" count as agreeing), secondary label, category or symbol, or — whatever they say —
when they're closer than one map symbol is wide (two readings of the same mark), unless one crop listed
both. Each connected group is one place (order-independent, unlike
greedy clustering). Confidence is the share of passes that found the place: crops of one pass
overlap, so a place seen twice in one pass still counts once. Below 1.0, or with the passes
disagreeing on what kind of place it is (`ICON_GROUPS`; "other" is no opinion, so other vs temple is not a
disagreement — spike 09), it goes to review — never dropped.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import median

from urbex_mapping.common.cjk import readings_agree
from urbex_mapping.contracts.map_annotation import ICON_GROUPS, ILLEGIBLE_CHAR, IconGroup, LegendEntry, POICandidate
from urbex_mapping.understanding.extract import CropDetection

ACCEPT_CONFIDENCE = 1.0
# Placement varies ~10–20 px per reading, and a label's center can sit 60+ px apart between two
# readings of the same name (Momoyama fixture: 桃山中學 at y=362 vs 430).
DEFAULT_RADIUS_PX = 80
# Printed symbols are ~15–20 px; two readings closer than this are the same mark.
SAME_MARK_PX = 20


@dataclass(frozen=True)
class Sightings:
    """Which passes found a place, and the kinds of place they saw there."""

    passes: frozenset[int]
    groups: frozenset[IconGroup]


@dataclass(frozen=True)
class PageDetection:
    pass_index: int
    crop_index: int
    page_x: int
    page_y: int
    detection: CropDetection


def _linked(a: PageDetection, b: PageDetection, radius_px: int) -> bool:
    distance_sq = (a.page_x - b.page_x) ** 2 + (a.page_y - b.page_y) ** 2
    if distance_sq > radius_px**2:
        return False
    da, db = a.detection, b.detection
    if da.label and db.label and readings_agree(da.label, db.label):
        return True
    shared = ((da.secondary_label, db.secondary_label), (da.symbol, db.symbol))
    if any(mine is not None and mine == theirs for mine, theirs in shared):
        return True
    if da.category == db.category:
        return True
    same_crop = (a.pass_index, a.crop_index) == (b.pass_index, b.crop_index)
    return distance_sq <= SAME_MARK_PX**2 and not same_crop


def _groups(detections: list[PageDetection], radius_px: int) -> list[list[PageDetection]]:
    parent = list(range(len(detections)))

    def root(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, a in enumerate(detections):
        for j in range(i + 1, len(detections)):
            if _linked(a, detections[j], radius_px):
                parent[root(i)] = root(j)
    groups: dict[int, list[PageDetection]] = {}
    for i, item in enumerate(detections):
        groups.setdefault(root(i), []).append(item)
    return list(groups.values())


def _center(group: list[PageDetection]) -> tuple[float, float]:
    return median(m.page_x for m in group), median(m.page_y for m in group)


def group_detections(detections: list[PageDetection], radius_px: int = DEFAULT_RADIUS_PX) -> list[list[PageDetection]]:
    """One group per place, top to bottom then left to right (the order `merge_groups` numbers them)."""
    return sorted(_groups(detections, radius_px), key=lambda g: (_center(g)[1], _center(g)[0]))


def sightings(group: list[PageDetection]) -> Sightings:
    return Sightings(
        frozenset(m.pass_index for m in group), frozenset(ICON_GROUPS[m.detection.category] for m in group)
    )


def kinds_agree(groups: frozenset[IconGroup]) -> bool:
    """At most one kind of place besides "other", which is no opinion (spike 09)."""
    return len(groups - {"other"}) <= 1


def draft_readings(group: list[PageDetection]) -> list[str]:
    """The group's distinct labels, most often read first (ties: first read first)."""
    labels = [m.detection.label for m in group if m.detection.label]
    return sorted(dict.fromkeys(labels), key=lambda label: -labels.count(label))


def merge_detections(
    detections: list[PageDetection], *, passes: int, id_prefix: str, radius_px: int = DEFAULT_RADIUS_PX
) -> list[POICandidate]:
    return merge_groups(group_detections(detections, radius_px), passes=passes, id_prefix=id_prefix)


def merge_groups(groups: list[list[PageDetection]], *, passes: int, id_prefix: str) -> list[POICandidate]:
    """One POICandidate per group, `poi_id` numbered in the groups' order."""
    pois = []
    for n, group in enumerate(groups):
        found = [m.detection for m in group]
        label = _most_legible(_most_common_all([d.label for d in found]))
        # Translation/modern name come from a detection that read the chosen label, so they describe it.
        source = next((d for d in found if d.label == label), found[0])
        seen = sightings(group)
        confidence = len(seen.passes) / passes
        agreed = kinds_agree(seen.groups)
        cx, cy = _center(group)
        pois.append(
            POICandidate(
                poi_id=f"{id_prefix}-{n}",
                pixel_xy=(round(cx), round(cy)),
                label_text=label,
                secondary_label=source.secondary_label or _most_common([d.secondary_label for d in found]),
                label_translation=source.translation,
                known_as=source.known_as,
                icon_class=_most_common([d.category for d in found]) or "other",
                description=source.description,
                symbol=_most_common([d.symbol for d in found]),
                confidence=confidence,
                review_status="auto_accepted" if confidence >= ACCEPT_CONFIDENCE and agreed else "needs_review",
            )
        )
    return pois


def infer_legend(pois: list[POICandidate]) -> list[LegendEntry]:
    """Symbol → meaning as used on this map. Inferred: the sheets carry no legend (spike §7.1)."""
    pairs = Counter((p.symbol, p.icon_class) for p in pois if p.symbol)
    best: dict[str, LegendEntry] = {}
    for (symbol, icon_class), _ in pairs.most_common():
        best.setdefault(symbol, LegendEntry(symbol=symbol, meaning=icon_class, origin="standard_inferred"))
    return sorted(best.values(), key=lambda e: e.symbol)


def _most_common[T](values: list[T | None]) -> T | None:
    present = [v for v in values if v is not None]
    return Counter(present).most_common(1)[0][0] if present else None


def _most_common_all[T](values: list[T | None]) -> list[T]:
    """Every value tied for most common, in first-seen order."""
    counts = Counter(v for v in values if v is not None)
    top = max(counts.values(), default=0)
    return [v for v, n in counts.items() if n == top]


def _most_legible(labels: list[str]) -> str | None:
    """Of tied readings, the one with the fewest illegible characters (月輪南陵 over 月?南陵)."""
    return min(labels, key=lambda label: label.count(ILLEGIBLE_CHAR), default=None)
