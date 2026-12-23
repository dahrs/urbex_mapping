"""Stage 3 runner: MapAnnotation → GeoreferencedMap JSON under `<processed>/georeference/` (spec §3, §5).

Per map (ROADMAP stage 3 plan, steps 1–7):
1. the prior: a bbox the sheet lies in (no printed corners needed: a ~35 km region worked as well as
   the sheet's own corners in spike 07);
2. candidate anchors from accepted names (`anchors.find_candidates`);
3. RANSAC + affine (`fit.ransac`), leave-one-out error per anchor;
4. gates: too few anchors or a high LOO error → `low_confidence` (stage 4 claims nothing missing);
5. every POI warped, with an uncertainty radius: the LOO 90th percentile, growing with the distance to
   the nearest anchor (provisional, research spot §6.4).

A source that already aligns its image (Konjaku tiles) is adopted as `source_provided` / `unverified`.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

import numpy as np

from urbex_mapping.common.geo import BBox
from urbex_mapping.common.osm import QUERIES, OsmFeature
from urbex_mapping.contracts.georeferenced_map import (
    ControlPoint,
    GeoreferencedMap,
    Quality,
    RejectedCandidate,
    WarpedPOI,
)
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.georeference.anchors import find_candidates
from urbex_mapping.georeference.fit import Fit, apply, leave_one_out, ransac
from urbex_mapping.georeference.projection import M_PER_DEG_LAT, LocalProjection

log = logging.getLogger(__name__)

STAGE_NAME = "georeference"
CODE_VERSION = "1"
MIN_ANCHORS = 6  # ROADMAP: leave-one-out is meaningless below ~6 points
MAX_HOLDOUT_P90_M = 300.0  # spike 07: 110 m median, ~220 m p90 on a good sheet
# Away from the anchors the affine extrapolates: +5 cm per metre to the nearest anchor (provisional).
RADIUS_GROWTH_PER_M = 0.05
SOURCE_PROVIDED_RADIUS_M = 100.0  # Konjaku's alignment, unchecked: about one label offset


class Gazetteer(Protocol):
    @property
    def source_version(self) -> str:
        """Names the data (e.g. an extract's file), so a new one re-runs the fits."""
        ...

    def features(self, bbox: BBox) -> list[OsmFeature]: ...


@dataclass
class GeoreferenceReport:
    georeferenced: int = 0
    skipped: int = 0
    no_annotation: int = 0
    quality: dict[str, int] = field(default_factory=dict)


class Georeferencer:
    def __init__(
        self, gazetteer: Gazetteer, *, min_anchors: int = MIN_ANCHORS, max_holdout_p90_m: float = MAX_HOLDOUT_P90_M
    ) -> None:
        if min_anchors < 4:
            raise ValueError("min_anchors must be at least 4: leave-one-out needs more than an affine's 3 points")
        self._gazetteer = gazetteer
        self._min_anchors = min_anchors
        self._max_p90 = max_holdout_p90_m

    @property
    def stage_version(self) -> str:
        queries = hashlib.sha256(repr(sorted(QUERIES.items())).encode()).hexdigest()[:8]
        osm = f"{queries},{self._gazetteer.source_version}"
        return f"{STAGE_NAME}@{CODE_VERSION}/osm:{osm}/gates:{self._min_anchors},{self._max_p90:g}"

    def georeference(
        self, annotation: MapAnnotation, annotation_hash: str, asset: RawMapAsset, prior: BBox
    ) -> GeoreferencedMap:
        base = {
            "source_ref": annotation.source_ref,
            "asset_content_hash": annotation.asset_content_hash,
            "annotation_content_hash": annotation_hash,
            "georeferenced_at": datetime.now(UTC),
            "stage_version": self.stage_version,
        }
        if asset.georeference is not None:
            return self._source_provided(annotation, asset, base)
        if annotation.page_kind != "map":
            return _without_fit(base, "failed", [f"page kind is {annotation.page_kind}, not a map"], [])

        projection = LocalProjection.centred_on(prior)
        places = find_candidates(annotation.pois, self._gazetteer.features(prior), projection)
        fit = ransac(places)
        if fit is None or len(fit.anchors) <= 3:
            rejected = [
                RejectedCandidate(
                    poi_id=p.poi.poi_id, label=p.poi.label_text or "", reason="no_fit", candidates=len(p.candidates)
                )
                for p in places
            ]
            return _without_fit(base, "failed", [f"no consistent fit from {len(places)} candidate place(s)"], rejected)

        errors = leave_one_out(fit.anchors)
        p90 = float(np.percentile(errors, 90))
        reasons = []
        if len(fit.anchors) < self._min_anchors:
            reasons.append(f"{len(fit.anchors)} anchors < {self._min_anchors}")
        if p90 > self._max_p90:
            reasons.append(f"leave-one-out p90 {p90:.0f} m > {self._max_p90:g} m")
        quality: Quality = "low_confidence" if reasons else "ok"
        anchor_ids = {a.place.poi.poi_id for a in fit.anchors}
        return GeoreferencedMap(
            **base,
            transform_kind="affine",
            pixel_to_lonlat=_to_lonlat_affine(fit, projection),
            control_points=[
                ControlPoint(
                    old_pixel_xy=a.place.poi.pixel_xy,
                    modern_lonlat=a.candidate.feature.lonlat,
                    source="poi_name",
                    from_poi_id=a.place.poi.poi_id,
                    modern_ref=a.candidate.feature.ref,
                    modern_name=a.candidate.feature.name,
                    holdout_error_m=round(e, 1),
                )
                for a, e in zip(fit.anchors, errors, strict=True)
            ],
            rejected_candidates=[
                RejectedCandidate(
                    poi_id=p.poi.poi_id,
                    label=p.poi.label_text or "",
                    reason="outside_fit",
                    candidates=len(p.candidates),
                )
                for p in places
                if p.poi.poi_id not in anchor_ids
            ],
            holdout_error_m_p90=round(p90, 1),
            quality=quality,
            quality_reasons=reasons,
            pois_modern=_warp(annotation, fit, projection, p90),
        )

    def _source_provided(
        self, annotation: MapAnnotation, asset: RawMapAsset, base: dict[str, object]
    ) -> GeoreferencedMap:
        assert asset.georeference is not None
        west, south, east, north = asset.georeference.bounds_lonlat
        # Linear in lon/lat: exact for lon, and Web Mercator's lat is linear to <1 m over a 4096 px block.
        matrix = (
            (east - west) / asset.width, 0.0, west,
            0.0, -(north - south) / asset.height, north,
        )  # fmt: skip
        pois = [
            WarpedPOI(
                poi_id=p.poi_id,
                lonlat=_affine_lonlat(matrix, *p.pixel_xy),
                uncertainty_radius_m=SOURCE_PROVIDED_RADIUS_M,
            )
            for p in annotation.pois
        ]
        return GeoreferencedMap(
            **base,
            transform_kind="source_provided",
            pixel_to_lonlat=matrix,
            control_points=[],
            rejected_candidates=[],
            holdout_error_m_p90=None,
            quality="unverified",
            quality_reasons=[f"alignment from the source ({asset.georeference.crs}), not checked"],
            pois_modern=pois,
        )


def _without_fit(
    base: dict[str, object], quality: Quality, reasons: list[str], rejected: list[RejectedCandidate]
) -> GeoreferencedMap:
    log.debug("no fit for %s: %s", base["source_ref"], reasons)
    return GeoreferencedMap(
        **base,
        transform_kind="none",
        pixel_to_lonlat=None,
        control_points=[],
        rejected_candidates=rejected,
        holdout_error_m_p90=None,
        quality=quality,
        quality_reasons=reasons,
        pois_modern=[],
    )


def _to_lonlat_affine(fit: Fit, projection: LocalProjection) -> tuple[float, float, float, float, float, float]:
    """pixel → metres → degrees is still affine: divide the metric rows by metres per degree."""
    m, kx, ky = fit.matrix, projection.m_per_deg_lon, M_PER_DEG_LAT
    return (
        float(m[0, 0] / kx), float(m[0, 1] / kx), float(projection.lon0 + m[0, 2] / kx),
        float(m[1, 0] / ky), float(m[1, 1] / ky), float(projection.lat0 + m[1, 2] / ky),
    )  # fmt: skip


def _affine_lonlat(m: tuple[float, float, float, float, float, float], px: float, py: float) -> tuple[float, float]:
    return m[0] * px + m[1] * py + m[2], m[3] * px + m[4] * py + m[5]


def _warp(annotation: MapAnnotation, fit: Fit, projection: LocalProjection, p90: float) -> list[WarpedPOI]:
    anchors = [(a.candidate.x_m, a.candidate.y_m) for a in fit.anchors]
    out = []
    for poi in annotation.pois:
        x, y = apply(fit.matrix, *poi.pixel_xy)
        nearest = min(math.dist((x, y), a) for a in anchors)
        lon, lat = projection.to_lonlat(x, y)
        out.append(
            WarpedPOI(
                poi_id=poi.poi_id,
                lonlat=(round(lon, 7), round(lat, 7)),
                uncertainty_radius_m=round(p90 + RADIUS_GROWTH_PER_M * nearest, 1),
            )
        )
    return out


def file_hash(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def georeference_assets(
    assets: Iterable[RawMapAsset],
    understanding_dir: Path,
    out_dir: Path,
    georeferencer: Georeferencer,
    prior: BBox,
) -> GeoreferenceReport:
    """Georeference each annotated asset unless done from the same annotation and stage version (spec §5)."""
    report = GeoreferenceReport()
    for asset in assets:
        annotation_path = understanding_dir / f"{asset.content_hash}.json"
        if not annotation_path.exists():
            report.no_annotation += 1
            continue
        annotation_hash = file_hash(annotation_path)
        path = out_dir / f"{asset.content_hash}.json"
        if path.exists():
            done = GeoreferencedMap.model_validate_json(path.read_text("utf-8"))
            if done.stage_version == georeferencer.stage_version and done.annotation_content_hash == annotation_hash:
                report.skipped += 1
                continue
        annotation = MapAnnotation.model_validate_json(annotation_path.read_text("utf-8"))
        result = georeferencer.georeference(annotation, annotation_hash, asset, prior)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(result.model_dump_json(indent=1), encoding="utf-8")
        report.georeferenced += 1
        report.quality[result.quality] = report.quality.get(result.quality, 0) + 1
        log.info(
            "georeferenced %s quality=%s anchors=%d loo_p90=%s",
            asset.source_ref, result.quality, len(result.control_points), result.holdout_error_m_p90,
        )  # fmt: skip
    log.info(
        "georeference done georeferenced=%d skipped=%d no_annotation=%d quality=%s",
        report.georeferenced, report.skipped, report.no_annotation, report.quality,
    )  # fmt: skip
    return report
