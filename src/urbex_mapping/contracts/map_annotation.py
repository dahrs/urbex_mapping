"""Stage 2's output (spec §2): one MapAnnotation per RawMapAsset, at `<processed>/understanding/<hash>.json`."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

PageKind = Literal["map", "cover", "duplicate_exposure", "other"]
ReviewStatus = Literal["auto_accepted", "needs_review", "confirmed", "rejected"]
IconClass = Literal[
    # religious
    "temple",
    "shrine",
    "church",
    # burial
    "tomb",
    "cemetery",
    # historic
    "castle_site",
    "ruins",
    "monument",
    # military
    "military",
    # civic
    "school",
    "government",
    "police",
    "post_office",
    "hospital",
    # industry
    "factory",
    "mine",
    "power_station",
    # transport
    "station",
    "bridge",
    "tunnel",
    "port",
    "lighthouse",
    # water
    "river",
    "pond",
    "waterfall",
    "dam",
    "well",
    # coast
    "beach",
    "cape",
    # landform
    "mountain",
    "pass",
    "cave",
    # land cover
    "park",
    "forest",
    # anything else
    "building",
    "other",
]
IconGroup = Literal[
    "religious",
    "burial",
    "historic",
    "military",
    "civic",
    "industry",
    "transport",
    "water",
    "coast",
    "landform",
    "land_cover",
    "other",
]
# Coarse kind of place, for agreement checks (castle_site vs ruins is not a real disagreement) and
# for stage 4's priority (spec §4: lost buildings and sites first, terrain change lower).
ICON_GROUPS: dict[IconClass, IconGroup] = {
    "temple": "religious",
    "shrine": "religious",
    "church": "religious",
    "tomb": "burial",
    "cemetery": "burial",
    "castle_site": "historic",
    "ruins": "historic",
    "monument": "historic",
    "military": "military",
    "school": "civic",
    "government": "civic",
    "police": "civic",
    "post_office": "civic",
    "hospital": "civic",
    "factory": "industry",
    "mine": "industry",
    "power_station": "industry",
    "station": "transport",
    "bridge": "transport",
    "tunnel": "transport",
    "port": "transport",
    "lighthouse": "transport",
    "river": "water",
    "pond": "water",
    "waterfall": "water",
    "dam": "water",
    "well": "water",
    "beach": "coast",
    "cape": "coast",
    "mountain": "landform",
    "pass": "landform",
    "cave": "landform",
    "park": "land_cover",
    "forest": "land_cover",
    "building": "other",
    "other": "other",
}


class LegendEntry(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    symbol: str
    meaning: IconClass
    origin: Literal["sheet", "standard_inferred"] = Field(
        description="read from the sheet's own legend, or inferred from the era's standard symbol set"
    )


# One illegible printed character in a label (stage 2 keeps the name's length: ??天皇陵).
ILLEGIBLE_CHAR = "?"


class POICandidate(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    poi_id: str = Field(description="stable within the annotation: <asset hash[:12]>-<n>")
    pixel_xy: tuple[int, int] = Field(description="full-resolution asset pixels, origin top-left (spec §0)")
    label_text: str | None = Field(
        description=f"exactly as printed, normal reading order; each {ILLEGIBLE_CHAR!r} stands for one printed "
        "character that could not be read reliably (??天皇陵: 5 characters, the first 2 illegible)"
    )
    secondary_label: str | None = Field(
        default=None,
        description="a second printed caption for the same place, in another language or script, as printed "
        "(e.g. the English caption on a bilingual sheet)",
    )
    label_translation: str | None
    known_as: str | None = Field(description="name the model knows the place by, not read from the map")
    icon_class: IconClass
    description: str | None = Field(description="what is drawn there, in a few English words")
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
