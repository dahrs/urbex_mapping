"""Stage 2's output (spec §2): one MapAnnotation per RawMapAsset, at `<processed>/understanding/<hash>.json`."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PageKind = Literal["map", "cover", "duplicate_exposure", "other"]
ReviewStatus = Literal["auto_accepted", "needs_review", "confirmed", "rejected"]
IconClass = Literal[
    "temple",
    "shrine",
    "school",
    "military",
    "government",
    "police",
    "post_office",
    "hospital",
    "factory",
    "castle_site",
    "ruins",
    "tomb",
    "monument",
    "station",
    "bridge",
    "other",
]


class LegendEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str
    meaning: IconClass
    origin: Literal["sheet", "standard_inferred"] = Field(
        description="read from the sheet's own legend, or inferred from the era's standard symbol set"
    )


class POICandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    poi_id: str = Field(description="stable within the annotation: <asset hash[:12]>-<n>")
    pixel_xy: tuple[int, int] = Field(description="full-resolution asset pixels, origin top-left (spec §0)")
    label_text: str | None = Field(description="exactly as printed, normal reading order")
    label_translation: str | None
    known_as: str | None = Field(description="name the model knows the place by, not read from the map")
    icon_class: IconClass
    symbol: str | None
    confidence: float = Field(ge=0, le=1, description="share of independent passes that detected it")
    review_status: ReviewStatus


class MapAnnotation(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_ref: str
    asset_content_hash: str
    page_kind: PageKind
    legend: list[LegendEntry]
    pois: list[POICandidate]
    annotated_at: datetime
    stage_version: str = Field(description="code, prompt and model versions (spec §0)")
