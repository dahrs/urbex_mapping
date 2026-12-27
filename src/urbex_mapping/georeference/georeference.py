"""Stage 3 runner: MapAnnotation → GeoreferencedMap JSON under `<processed>/georeference/` (spec §3, §5).

Per map (ROADMAP stage 3 plan, steps 1–7):
1. the prior: the catalogue's frame of the sheet + ~1 km when the source gives it (Stanford), else a bbox
   the run's maps lie in (a ~35 km region worked as well as the sheet's own corners in spike 07);
2. candidate anchors from accepted names (`anchors.find_candidates`);
3. RANSAC + affine (`fit.ransac`), leave-one-out error per anchor;
4. gates: too few anchors or a high LOO error → `low_confidence` (stage 4 claims nothing missing);
5. every POI warped, with an uncertainty radius: the LOO 90th percentile, growing with the distance to
   the nearest anchor (provisional, research spot §6.4);
6. with catalogue corners, the printed frame is looked for where the fit puts them (`frame.check_frame`). Found,
   the sheet is fitted from it instead (`frame_fit`): the frame fixes scale, rotation and shape, the names
   only its position, and its own gates decide its quality (spec §3, amended 2026-12-26). Not found, the names
   fit stands, its radius at least the error measured against the frame where it was measured.

A source that already aligns its image (Konjaku tiles) is adopted as `source_provided` / `unverified`.
"""

from __future__ import annotations

import hashlib
import logging
import math
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from urbex_mapping.common.geo import BBox, frame_corners_wgs84
from urbex_mapping.common.osm import QUERIES, Gazetteer
from urbex_mapping.common.projection import M_PER_DEG_LAT, LocalProjection
from urbex_mapping.contracts.georeferenced_map import (
    ControlPoint,
    FrameCheck,
    GeoreferencedMap,
    Quality,
    RejectedCandidate,
    WarpedPOI,
)
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.raw_map_asset import RawMapAsset
from urbex_mapping.georeference.anchors import Place, find_candidates
from urbex_mapping.georeference.fit import Anchor, Fit, apply, leave_one_out, ransac
from urbex_mapping.georeference.frame import check_frame, frame_error_m, measure_against_frame
from urbex_mapping.georeference.frame_fit import FrameFit, fit_frame

log = logging.getLogger(__name__)

STAGE_NAME = "georeference"
CODE_VERSION = "3"
MIN_ANCHORS = 6  # ROADMAP: leave-one-out is meaningless below ~6 points
MAX_HOLDOUT_P90_M = 300.0  # spike 07: 110 m median, ~220 m p90 on a good sheet
# Away from the anchors the affine extrapolates: +5 cm per metre to the nearest anchor (provisional).
RADIUS_GROWTH_PER_M = 0.05
SOURCE_PROVIDED_RADIUS_M = 100.0  # Konjaku's alignment, unchecked: about one label offset
# Catalogue frame + this: a name may match a feature whose centre lies just outside the sheet.
SHEET_PRIOR_PAD_DEG = 0.01
MAX_FRAME_ERROR_M = MAX_HOLDOUT_P90_M
# A frame fit's position rests on a median of names, so fewer suffice than for the names' own 6-parameter affine.
MIN_FRAME_ANCHORS = 4
# The names' offset from the frame: 39–84 m on the 8 pilot sheets; much more means a wrong frame line or wrong names.
MAX_FRAME_SHIFT_M = 150.0
# A frame fit's radius: its names' LOO p90 × this. The names that set it were chosen within INLIER_M, so their
# spread understates the error; ×1.6 puts 89 % of the POIs a name or height matched (179 on 8 sheets) within
# their radius, as the names fit's radius did (leave one sheet out: factor 1.2–1.95).
FRAME_RADIUS_FACTOR = 1.6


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
        self,
        annotation: MapAnnotation,
        annotation_hash: str,
        asset: RawMapAsset,
        prior: BBox,
        *,
        image_path: Path | None = None,
    ) -> GeoreferencedMap:
        """`prior`: where the maps lie, used when the asset has no catalogue extent. `image_path`: the asset's
        image, for the frame check (skipped without it)."""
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

        area = sheet_prior(asset) or prior
        projection = LocalProjection.centred_on(area)
        places = find_candidates(annotation.pois, self._gazetteer.features(area), projection)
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
        matrix = _to_lonlat_affine(fit, projection)
        frame: FrameCheck | None = None
        if asset.catalogue_extent is not None and image_path is not None:
            frame = check_frame(image_path, asset.catalogue_extent, matrix)
            if frame is not None:
                framed = fit_frame(frame.corners_px, asset.catalogue_extent, fit.anchors, places, projection)
                if framed is not None:
                    log.debug("%s: names fit %.0f m from the frame", asset.source_ref, frame.error_m_median)
                    return self._from_frame(annotation, asset, base, places, framed, projection)
            if frame is not None and frame.error_m_median > MAX_FRAME_ERROR_M:
                reasons.append(f"printed frame: median error {frame.error_m_median:.0f} m > {MAX_FRAME_ERROR_M:g} m")
        quality: Quality = "low_confidence" if reasons else "ok"
        anchor_ids = {a.place.poi.poi_id for a in fit.anchors}
        return GeoreferencedMap(
            **base,
            transform_kind="affine",
            pixel_to_lonlat=matrix,
            control_points=_name_control_points(fit.anchors, errors),
            rejected_candidates=_outside_fit(places, anchor_ids),
            holdout_error_m_p90=round(p90, 1),
            quality=quality,
            quality_reasons=reasons,
            frame_check=frame,
            pois_modern=_warp(annotation, fit, projection, p90, _frame_error(asset, frame, matrix)),
        )

    def _from_frame(
        self,
        annotation: MapAnnotation,
        asset: RawMapAsset,
        base: dict[str, object],
        places: list[Place],
        framed: FrameFit,
        projection: LocalProjection,
    ) -> GeoreferencedMap:
        assert asset.catalogue_extent is not None
        p90 = float(np.percentile(framed.anchor_errors_m, 90))
        shift = math.hypot(*framed.shift_m)
        reasons = []
        if len(framed.anchors) < MIN_FRAME_ANCHORS:
            reasons.append(f"{len(framed.anchors)} anchors < {MIN_FRAME_ANCHORS}")
        if p90 > self._max_p90:
            reasons.append(f"leave-one-out p90 {p90:.0f} m > {self._max_p90:g} m")
        if shift > MAX_FRAME_SHIFT_M:
            reasons.append(f"names {shift:.0f} m off the printed frame > {MAX_FRAME_SHIFT_M:g} m")
        matrix = _to_lonlat_affine(Fit(framed.matrix, framed.anchors), projection)
        corners = [
            ControlPoint(
                old_pixel_xy=px,
                modern_lonlat=(round(ll[0], 7), round(ll[1], 7)),
                source="frame_corner",
                from_poi_id=None,
                modern_ref=None,
                modern_name=None,
                holdout_error_m=round(e, 1),
            )
            for px, ll, e in zip(framed.corners_px, framed.corner_lonlat, framed.corner_errors_m, strict=True)
        ]
        anchor_ids = {a.place.poi.poi_id for a in framed.anchors}
        return GeoreferencedMap(
            **base,
            transform_kind="frame",
            pixel_to_lonlat=matrix,
            control_points=corners + _name_control_points(framed.anchors, framed.anchor_errors_m),
            rejected_candidates=_outside_fit(places, anchor_ids),
            holdout_error_m_p90=round(p90, 1),
            quality="low_confidence" if reasons else "ok",
            quality_reasons=reasons,
            frame_check=measure_against_frame(framed.corners_px, asset.catalogue_extent, matrix),
            pois_modern=[
                WarpedPOI(
                    poi_id=poi.poi_id,
                    lonlat=_rounded(projection.to_lonlat(*apply(framed.matrix, *poi.pixel_xy))),
                    uncertainty_radius_m=round(FRAME_RADIUS_FACTOR * p90, 1),
                )
                for poi in annotation.pois
            ],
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


def _name_control_points(anchors: tuple[Anchor, ...], errors: list[float]) -> list[ControlPoint]:
    return [
        ControlPoint(
            old_pixel_xy=a.place.poi.pixel_xy,
            modern_lonlat=a.candidate.feature.lonlat,
            source="poi_name",
            from_poi_id=a.place.poi.poi_id,
            modern_ref=a.candidate.feature.ref,
            modern_name=a.candidate.feature.name,
            holdout_error_m=round(e, 1),
        )
        for a, e in zip(anchors, errors, strict=True)
    ]


def _outside_fit(places: list[Place], anchor_ids: set[str]) -> list[RejectedCandidate]:
    return [
        RejectedCandidate(
            poi_id=p.poi.poi_id, label=p.poi.label_text or "", reason="outside_fit", candidates=len(p.candidates)
        )
        for p in places
        if p.poi.poi_id not in anchor_ids
    ]


def _rounded(lonlat: tuple[float, float]) -> tuple[float, float]:
    return round(lonlat[0], 7), round(lonlat[1], 7)


def sheet_prior(asset: RawMapAsset) -> BBox | None:
    """The catalogue's frame in WGS84 plus a margin, or None when the catalogue gives none."""
    if asset.catalogue_extent is None:
        return None
    corners = frame_corners_wgs84(asset.catalogue_extent).values()
    pad = SHEET_PRIOR_PAD_DEG
    return BBox(
        min(c[0] for c in corners) - pad,
        min(c[1] for c in corners) - pad,
        max(c[0] for c in corners) + pad,
        max(c[1] for c in corners) + pad,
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


def _frame_error(
    asset: RawMapAsset, frame: FrameCheck | None, matrix: tuple[float, float, float, float, float, float]
) -> Callable[[float, float], float] | None:
    """The frame-measured error at a pixel, when the frame was found."""
    extent = asset.catalogue_extent
    if frame is None or extent is None:
        return None
    return lambda px, py: frame_error_m(frame.corners_px, extent, matrix, px, py)


def _warp(
    annotation: MapAnnotation,
    fit: Fit,
    projection: LocalProjection,
    p90: float,
    frame_error: Callable[[float, float], float] | None,
) -> list[WarpedPOI]:
    anchors = [(a.candidate.x_m, a.candidate.y_m) for a in fit.anchors]
    out = []
    for poi in annotation.pois:
        x, y = apply(fit.matrix, *poi.pixel_xy)
        nearest = min(math.dist((x, y), a) for a in anchors)
        lon, lat = projection.to_lonlat(x, y)
        radius = p90 + RADIUS_GROWTH_PER_M * nearest
        if frame_error is not None:  # measured, not estimated: never below what the frame shows
            radius = max(radius, frame_error(*poi.pixel_xy))
        out.append(
            WarpedPOI(poi_id=poi.poi_id, lonlat=(round(lon, 7), round(lat, 7)), uncertainty_radius_m=round(radius, 1))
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
    *,
    raw_dir: Path | None = None,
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
        image_path = raw_dir / asset.local_path if raw_dir is not None else None
        result = georeferencer.georeference(annotation, annotation_hash, asset, prior, image_path=image_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(result.model_dump_json(indent=1), encoding="utf-8")
        report.georeferenced += 1
        report.quality[result.quality] = report.quality.get(result.quality, 0) + 1
        frame = result.frame_check
        log.info(
            "georeferenced %s quality=%s anchors=%d loo_p90=%s frame_max=%s",
            asset.source_ref, result.quality, len(result.control_points), result.holdout_error_m_p90,
            frame.error_m_max if frame else None,
        )  # fmt: skip
    log.info(
        "georeference done georeferenced=%d skipped=%d no_annotation=%d quality=%s",
        report.georeferenced, report.skipped, report.no_annotation, report.quality,
    )  # fmt: skip
    return report
