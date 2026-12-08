"""Detections from all crops and passes → one POICandidate per place, with cross-check confidence (spec §2).

Two detections are linked when they're within `radius_px` and agree on category or label; each
connected group is one place (order-independent, unlike greedy clustering). Confidence is the share
of passes that found the place: crops of one pass overlap, so a place seen twice in one pass still
counts once. Anything below 1.0 goes to review, never dropped.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from statistics import median

from urbex_mapping.contracts.map_annotation import LegendEntry, POICandidate
from urbex_mapping.understanding.extract import CropDetection

ACCEPT_CONFIDENCE = 1.0
DEFAULT_RADIUS_PX = 48


@dataclass(frozen=True)
class PageDetection:
    pass_index: int
    page_x: int
    page_y: int
    detection: CropDetection


def _linked(a: PageDetection, b: PageDetection, radius_px: int) -> bool:
    if (a.page_x - b.page_x) ** 2 + (a.page_y - b.page_y) ** 2 > radius_px**2:
        return False
    same_label = a.detection.label is not None and a.detection.label == b.detection.label
    return same_label or a.detection.category == b.detection.category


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


def merge_detections(
    detections: list[PageDetection], *, passes: int, id_prefix: str, radius_px: int = DEFAULT_RADIUS_PX
) -> list[POICandidate]:
    pois = []
    groups = sorted(_groups(detections, radius_px), key=lambda g: (_center(g)[1], _center(g)[0]))
    for n, group in enumerate(groups):
        found = [m.detection for m in group]
        label = _most_common([d.label for d in found])
        # Translation/modern name come from a detection that read the chosen label, so they describe it.
        source = next((d for d in found if d.label == label), found[0])
        confidence = len({m.pass_index for m in group}) / passes
        cx, cy = _center(group)
        pois.append(
            POICandidate(
                poi_id=f"{id_prefix}-{n}",
                pixel_xy=(round(cx), round(cy)),
                label_text=label,
                label_translation=source.translation,
                known_as=source.known_as,
                icon_class=_most_common([d.category for d in found]) or "other",
                symbol=_most_common([d.symbol for d in found]),
                confidence=confidence,
                review_status="auto_accepted" if confidence >= ACCEPT_CONFIDENCE else "needs_review",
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
