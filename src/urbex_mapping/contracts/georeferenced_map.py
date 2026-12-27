"""Stage 3's output (spec §3): one GeoreferencedMap per MapAnnotation, at `<processed>/georeference/<hash>.json`."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

# affine: fitted to the names. frame: from the printed frame's corners, shifted onto the names (spec §3).
TransformKind = Literal["affine", "frame", "source_provided", "none"]
# ok: enough anchors, low leave-one-out error. low_confidence: a fit exists but fails a gate — stage 4 must
# not claim anything missing from it. unverified: adopted from the source, never checked. failed: no fit.
Quality = Literal["ok", "low_confidence", "unverified", "failed"]
LonLat = tuple[float, float]


class ControlPoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    old_pixel_xy: tuple[float, float] = Field(description="full-resolution asset pixels (spec §0)")
    modern_lonlat: LonLat = Field(
        description="WGS84 (lon, lat) of the matched modern feature, or the catalogue's corner"
    )
    source: Literal["poi_name", "frame_corner", "manual"]
    from_poi_id: str | None = Field(description="the §2 POI it came from; stage 4 reports it as control_point")
    modern_ref: str | None = Field(description="e.g. osm:node/123")
    modern_name: str | None
    holdout_error_m: float = Field(
        ge=0,
        description="distance from the fit without this point to the point (LOO); a frame corner's: from the "
        "affine through the other three corners",
    )


class RejectedCandidate(BaseModel):
    """A name that proposed a control point but was not accepted (ROADMAP stage 3 plan, step 3)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    poi_id: str
    label: str
    reason: Literal["no_fit", "outside_fit"]
    candidates: int = Field(ge=1, description="modern features its name matched")


class WarpedPOI(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    poi_id: str
    lonlat: LonLat
    uncertainty_radius_m: float = Field(gt=0)


class FrameCheck(BaseModel):
    """The fit against the sheet's printed frame, found in the image near where the fit puts the catalogue's
    corners: an error measured independently of the anchors (georeference/frame.py)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    corners_px: list[tuple[float, float]] = Field(description="frame corners found, tl, tr, bl, br (spec §0)")
    error_m_median: float = Field(ge=0, description="over a 5 × 5 grid of the frame")
    error_m_max: float = Field(ge=0)


class GeoreferencedMap(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_ref: str
    asset_content_hash: str
    annotation_content_hash: str = Field(description="sha256 of the MapAnnotation file it was built from")
    transform_kind: TransformKind
    pixel_to_lonlat: tuple[float, float, float, float, float, float] | None = Field(
        description="affine (a, b, c, d, e, f): lon = a·x + b·y + c, lat = d·x + e·y + f; None when there is no fit"
    )
    control_points: list[ControlPoint]
    rejected_candidates: list[RejectedCandidate]
    holdout_error_m_p90: float | None = Field(
        description="90th percentile of the name control points' LOO errors (a frame fit's corners fix its shape, "
        "not its position, so they don't count)"
    )
    quality: Quality
    quality_reasons: list[str]
    # None: no catalogue corners, no fit, or the frame not found where the fit puts it.
    frame_check: FrameCheck | None = None
    pois_modern: list[WarpedPOI]
    georeferenced_at: datetime
    stage_version: str
