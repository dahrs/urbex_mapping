"""Stage 4 runner: GeoreferencedMap (+ its MapAnnotation) → MapDiff under `<processed>/diff/` (spec §4, §5).

Per map: today's features around its footprint (the printed frame when stage 3 found it, else the whole image),
`compare.compare_map`, then `<hash>.json` (MapDiff) and `<hash>.geojson`. After every map: `all.geojson` and
`index.html`, the review page (every map; each missing place with a crop of the old sheet), both without the
new_in_modern entries.
"""

from __future__ import annotations

import hashlib
import json
import logging
import math
from collections import Counter
from collections.abc import Callable, Iterable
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
from urbex_mapping.contracts.map_diff import MapDiff
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.diff.compare import ModernLayer, compare_map, inside_ring
from urbex_mapping.diff.export import crop_data_uri, to_geojson, viewer_html, without_new_in_modern

log = logging.getLogger(__name__)

STAGE_NAME = "diff"
CODE_VERSION = "5"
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


def stage_version(gazetteer_source: str) -> str:
    queries = hashlib.sha256(repr(sorted(QUERIES.items())).encode()).hexdigest()[:8]
    return f"{STAGE_NAME}@{CODE_VERSION}/osm:{queries},{gazetteer_source}"


def diff_map(
    asset: RawMapAsset,
    annotation: MapAnnotation,
    georeferenced: GeoreferencedMap,
    georeferenced_hash: str,
    gazetteer: Gazetteer,
) -> MapDiff:
    ring = footprint(georeferenced, asset)
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    area = BBox(min(lons) - AREA_PAD_DEG, min(lats) - AREA_PAD_DEG, max(lons) + AREA_PAD_DEG, max(lats) + AREA_PAD_DEG)
    layer = ModernLayer.build(gazetteer.features(area), LocalProjection.centred_on(area))
    source = gazetteer.source_version
    return MapDiff(
        source_ref=asset.source_ref,
        title=asset.title,
        edition_year=asset.edition_year,
        asset_content_hash=asset.content_hash,
        georeference_content_hash=georeferenced_hash,
        map_quality=georeferenced.quality,
        footprint_lonlat=ring,
        entries=compare_map(annotation, georeferenced, layer, ring, frame_test(georeferenced, asset)),
        modern_source=source,
        diffed_at=datetime.now(UTC),
        stage_version=stage_version(source),
    )


def diff_assets(
    assets: Iterable[RawMapAsset],
    processed_dir: Path,
    raw_dir: Path,
    gazetteer: Gazetteer,
) -> DiffReport:
    """Diff each georeferenced asset unless done from the same fit and stage version (spec §5); then rewrite
    `all.geojson` and `index.html` from every diff on disk for these assets."""
    report = DiffReport()
    out_dir = processed_dir / STAGE_NAME
    version = stage_version(gazetteer.source_version)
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
        diff = diff_map(asset, annotation, georeferenced, georef_hash, gazetteer)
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
