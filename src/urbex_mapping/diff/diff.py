"""Stage 4 runner: GeoreferencedMap (+ its MapAnnotation) → MapDiff under `<processed>/diff/` (spec §4, §5).

Per map: today's features around its footprint (the printed frame when stage 3 found it, else the whole image),
`compare.compare_map`, then the symbol check (`symbol_check`) on each place it would list, comparing a
reclassified place again as its new kind; then `<hash>.json` (MapDiff) and `<hash>.geojson`. After every map:
`all.geojson` and `index.html`, the review page (every map; each missing place with a crop of the old sheet),
both without the new_in_modern entries.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np
from PIL import Image

from urbex_mapping.common.geo import CORNERS, BBox, frame_corners_wgs84
from urbex_mapping.common.osm import QUERIES, Gazetteer
from urbex_mapping.common.projection import M_PER_DEG_LAT, LocalProjection
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap, LonLat
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.map_diff import DiffEntry, MapDiff
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.diff.compare import ModernLayer, compare_map, inside_ring
from urbex_mapping.diff.export import crop_data_uri, to_geojson, viewer_html, without_new_in_modern
from urbex_mapping.diff.symbol_check import CheckResult, SymbolChecker, is_checkable, metres_per_pixel, named_for_kind

log = logging.getLogger(__name__)

STAGE_NAME = "diff"
CODE_VERSION = "6"
# Features this far around the footprint: a POI on the frame's edge with a ~500 m radius still sees its neighbours.
AREA_PAD_DEG = 0.01
# A POI this far past the frame still counts as inside it: a label printed across the frame line.
FRAME_MARGIN_PX = 15.0
# The catalogue frame mapped through the fit is off by the fit's error (frame checks: up to ~340 m at a corner).
PREDICTED_FRAME_MARGIN_M = 350.0


@dataclass
class DiffReport:
    diffed: int = 0
    skipped: int = 0
    not_ready: int = 0
    status: Counter[str] = field(default_factory=Counter)


def footprint(georeferenced: GeoreferencedMap, asset: RawMapAsset) -> list[LonLat]:
    """The map's area today as a closed ring (tl, tr, br, bl, tl): the printed frame when found, else the image."""
    if georeferenced.pixel_to_lonlat is None:
        return []
    a, b, c, d, e, f = georeferenced.pixel_to_lonlat
    if georeferenced.frame_check is not None:
        tl, tr, bl, br = georeferenced.frame_check.corners_px
    else:
        tl, tr, bl, br = (
            (0.0, 0.0),
            (float(asset.width), 0.0),
            (0.0, float(asset.height)),
            (float(asset.width), float(asset.height)),
        )
    ring = [tl, tr, br, bl, tl]
    return [(round(a * x + b * y + c, 7), round(d * x + e * y + f, 7)) for x, y in ring]


def frame_test(georeferenced: GeoreferencedMap, asset: RawMapAsset) -> Callable[[tuple[int, int]], bool] | None:
    """Whether a pixel lies inside the map frame: the frame stage 3 found, else the catalogue's corners mapped
    through the fit, widened by PREDICTED_FRAME_MARGIN_M for the fit's error; None when neither is known."""
    if georeferenced.frame_check is not None:
        tl, tr, bl, br = georeferenced.frame_check.corners_px
        margin_px = FRAME_MARGIN_PX
    elif asset.catalogue_extent is not None and georeferenced.pixel_to_lonlat is not None:
        a, b, c, d, e, f = georeferenced.pixel_to_lonlat
        inverse = np.linalg.inv(np.array([[a, b], [d, e]]))
        corners = frame_corners_wgs84(asset.catalogue_extent)
        tl, tr, bl, br = (tuple(inverse @ np.array([lon - c, lat - f])) for lon, lat in (corners[k] for k in CORNERS))
        projection = LocalProjection(*corners["tl"])
        m_per_px = math.sqrt(abs(a * e - b * d) * projection.m_per_deg_lon * M_PER_DEG_LAT)
        margin_px = PREDICTED_FRAME_MARGIN_M / m_per_px
    else:
        return None
    centre = np.mean([tl, tr, bl, br], axis=0)
    ring = np.array([tl, tr, br, bl, tl], dtype=float)
    # Widen the frame outward from its centre by the margin (a few px for a found frame, the fit's error otherwise).
    scale = 1 + margin_px / (np.linalg.norm(ring[:4] - centre, axis=1).mean())
    widened = centre + (ring - centre) * scale
    return lambda xy: inside_ring(widened, (float(xy[0]), float(xy[1])))


def stage_version(gazetteer_source: str, checker: SymbolChecker | None = None) -> str:
    queries = hashlib.sha256(repr(sorted(QUERIES.items())).encode()).hexdigest()[:8]
    version = f"{STAGE_NAME}@{CODE_VERSION}/osm:{queries},{gazetteer_source}"
    return version + (f"/{checker.version}" if checker else "")


def diff_map(
    asset: RawMapAsset,
    annotation: MapAnnotation,
    georeferenced: GeoreferencedMap,
    georeferenced_hash: str,
    gazetteer: Gazetteer,
    checker: SymbolChecker | None = None,
    page: Callable[[], Image.Image] | None = None,
) -> MapDiff:
    """`page()`: the old sheet, loaded only when `checker` has a place to look at."""
    ring = footprint(georeferenced, asset)
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    area = BBox(min(lons) - AREA_PAD_DEG, min(lats) - AREA_PAD_DEG, max(lons) + AREA_PAD_DEG, max(lats) + AREA_PAD_DEG)
    layer = ModernLayer.build(gazetteer.features(area), LocalProjection.centred_on(area))
    source = gazetteer.source_version
    in_frame = frame_test(georeferenced, asset)
    entries = compare_map(annotation, georeferenced, layer, ring, in_frame)
    if checker is not None and page is not None:
        results = _check_symbols(entries, annotation, georeferenced, checker, page)
        if results:
            entries = _with_checks(annotation, georeferenced, layer, ring, in_frame, results)
            log.info(
                "symbol check %s checked=%d %s",
                asset.source_ref, len(results), dict(Counter(r.outcome for r in results.values())),
            )  # fmt: skip
    return MapDiff(
        source_ref=asset.source_ref,
        title=asset.title,
        edition_year=asset.edition_year,
        asset_content_hash=asset.content_hash,
        georeference_content_hash=georeferenced_hash,
        map_quality=georeferenced.quality,
        footprint_lonlat=ring,
        entries=entries,
        modern_source=source,
        diffed_at=datetime.now(UTC),
        stage_version=stage_version(source, checker),
    )


def _listed(entry: DiffEntry) -> bool:
    """What the review page lists: a lost building or site (priority 1), or a weak match."""
    return entry.weak_match or (entry.status == "missing_in_modern" and entry.highlight_priority == 1)


def _check_symbols(
    entries: Sequence[DiffEntry],
    annotation: MapAnnotation,
    georeferenced: GeoreferencedMap,
    checker: SymbolChecker,
    page: Callable[[], Image.Image],
) -> dict[str, CheckResult]:
    """The check's result per poi_id, for each place that would be listed and whose kind has a symbol."""
    pois = {p.poi_id: p for p in annotation.pois}
    assert georeferenced.pixel_to_lonlat is not None
    results = {}
    for entry in entries:
        poi = pois.get(entry.poi_id or "")
        if poi is None or not _listed(entry) or not is_checkable(poi):
            continue
        if named_for_kind(poi):
            results[poi.poi_id] = CheckResult("named", poi.icon_class)
            continue
        m_per_px = metres_per_pixel(georeferenced.pixel_to_lonlat, entry.lonlat[1])
        results[poi.poi_id] = checker.check(page(), poi, m_per_px)
        log.debug("symbol check %s %s: %s", poi.poi_id, poi.icon_class, results[poi.poi_id])
    return results


def _with_checks(
    annotation: MapAnnotation,
    georeferenced: GeoreferencedMap,
    layer: ModernLayer,
    ring: list[LonLat],
    in_frame: Callable[[tuple[int, int]], bool] | None,
    results: dict[str, CheckResult],
) -> list[DiffEntry]:
    """Compare again with each reclassified place as the kind its symbol shows, and record every check."""
    pois = [
        p.model_copy(update={"icon_class": results[p.poi_id].icon_class}) if p.poi_id in results else p
        for p in annotation.pois
    ]
    entries = compare_map(annotation.model_copy(update={"pois": pois}), georeferenced, layer, ring, in_frame)
    original = {p.poi_id: p.icon_class for p in annotation.pois}
    checked = []
    for entry in entries:
        result = results.get(entry.poi_id or "")
        if result is not None:
            read_as = original[entry.poi_id or ""] if result.outcome == "reclassified" else None
            entry = entry.model_copy(update={"symbol_check": result.outcome, "read_as": read_as})
        checked.append(entry)
    return checked


def diff_assets(
    assets: Iterable[RawMapAsset],
    processed_dir: Path,
    raw_dir: Path,
    gazetteer: Gazetteer,
    checker: SymbolChecker | None = None,
) -> DiffReport:
    """Diff each georeferenced asset unless done from the same fit and stage version (spec §5); then rewrite
    `all.geojson` and `index.html` from every diff on disk for these assets. `checker`: the symbol check (None:
    places are listed as stage 2 read them)."""
    report = DiffReport()
    out_dir = processed_dir / STAGE_NAME
    version = stage_version(gazetteer.source_version, checker)
    done: list[tuple[RawMapAsset, MapDiff]] = []
    for asset in assets:
        georef_path = processed_dir / "georeference" / f"{asset.content_hash}.json"
        annotation_path = processed_dir / "understanding" / f"{asset.content_hash}.json"
        if not georef_path.exists() or not annotation_path.exists():
            report.not_ready += 1
            continue
        georef_hash = hashlib.sha256(georef_path.read_bytes()).hexdigest()
        path = out_dir / f"{asset.content_hash}.json"
        if path.exists():
            existing = MapDiff.model_validate_json(path.read_text("utf-8"))
            if existing.stage_version == version and existing.georeference_content_hash == georef_hash:
                report.skipped += 1
                done.append((asset, existing))
                continue
        georeferenced = GeoreferencedMap.model_validate_json(georef_path.read_text("utf-8"))
        annotation_hash = hashlib.sha256(annotation_path.read_bytes()).hexdigest()
        # No fit, or a fit of an older annotation (stage 3 has not caught up): nothing to compare yet.
        if georeferenced.pixel_to_lonlat is None or georeferenced.annotation_content_hash != annotation_hash:
            report.not_ready += 1
            continue
        annotation = MapAnnotation.model_validate_json(annotation_path.read_text("utf-8"))
        diff = diff_map(asset, annotation, georeferenced, georef_hash, gazetteer, checker, _page_loader(raw_dir, asset))
        out_dir.mkdir(parents=True, exist_ok=True)
        path.write_text(diff.model_dump_json(indent=1), "utf-8")
        path.with_suffix(".geojson").write_text(json.dumps(to_geojson([diff]), ensure_ascii=False), "utf-8")
        counts = Counter(e.status for e in diff.entries)
        report.diffed += 1
        report.status.update(counts)
        done.append((asset, diff))
        log.info("diffed %s quality=%s %s", asset.source_ref, diff.map_quality, dict(counts))
    if done:
        diffs = [d for _, d in done]
        out_dir.mkdir(parents=True, exist_ok=True)
        all_maps = to_geojson(without_new_in_modern(diffs))
        (out_dir / "all.geojson").write_text(json.dumps(all_maps, ensure_ascii=False), "utf-8")
        (out_dir / "index.html").write_text(viewer_html(diffs, _crops(done, processed_dir, raw_dir)), "utf-8")
    log.info(
        "diff done diffed=%d skipped=%d not_ready=%d status=%s",
        report.diffed, report.skipped, report.not_ready, dict(report.status),
    )  # fmt: skip
    return report


def _page_loader(raw_dir: Path, asset: RawMapAsset) -> Callable[[], Image.Image]:
    """The old sheet, read from disk on the first call only."""
    loaded: list[Image.Image] = []

    def page() -> Image.Image:
        if not loaded:
            with Image.open(raw_dir / asset.local_path) as image:
                loaded.append(image.convert("RGB"))
        return loaded[0]

    return page


def _crops(done: list[tuple[RawMapAsset, MapDiff]], processed_dir: Path, raw_dir: Path) -> dict[str, str]:
    """A crop of the old sheet per missing place and weak match, keyed `source_ref|poi_id`."""
    crops: dict[str, str] = {}
    for asset, diff in done:
        missing = {e.poi_id for e in diff.entries if (e.status == "missing_in_modern" or e.weak_match) and e.poi_id}
        if not missing:
            continue
        annotation_path = processed_dir / "understanding" / f"{asset.content_hash}.json"
        annotation = MapAnnotation.model_validate_json(annotation_path.read_text("utf-8"))
        with Image.open(raw_dir / asset.local_path) as image:
            page = image.convert("RGB")
        for poi in annotation.pois:
            if poi.poi_id in missing:
                crops[f"{asset.source_ref}|{poi.poi_id}"] = crop_data_uri(page, poi.pixel_xy)
    return crops
