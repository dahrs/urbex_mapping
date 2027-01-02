"""Stage 4's output (spec §4): one MapDiff per GeoreferencedMap, at `<processed>/diff/<hash>.json`, plus the same
as GeoJSON (`<hash>.geojson`, and every map in `all.geojson`) for QGIS or any web map."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from urbex_mapping.contracts.georeferenced_map import LonLat, Quality
from urbex_mapping.contracts.map_annotation import IconClass, IconGroup, ReviewStatus

# control_point: forced onto a modern feature by stage 3, so matching it proves nothing (never matched/missing).
# unclear: nothing to compare (no modern counterpart for its kind, no label and no symbol), or a missing claim
# withheld because the map's fit is not `ok` (spec §3).
DiffStatus = Literal["matched", "missing_in_modern", "new_in_modern", "control_point", "unclear"]
# How a match was made: the same name nearby (strong), a surveyed point of the same height within the radius (strong:
# a mountain's printed height, spec §4), or only the same kind within the radius (weak in a dense city: 2,069
# temples on one Kyoto sheet, spike 08).
MatchKind = Literal["name", "height", "kind"]
# Stage 4's look at the old sheet itself, for a place it would list (missing, or a weak match) whose kind has a
# symbol (spec §4): confirmed = the place's symbol is drawn there; reclassified = another kind's symbol is, so the
# place was compared again as that kind (`read_as` keeps stage 2's); not_seen = no place symbol there (most are
# stage 2 misreads, spike 14); named = not looked at, its printed name already says its kind (寺, 神社, ...).
SymbolCheck = Literal["confirmed", "reclassified", "not_seen", "named"]
# 1 lost buildings and sites, 2 transport, 3 terrain and the rest (spec §4: terrain never competes with missing POIs).
Priority = Literal[1, 2, 3]


class ModernMatch(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    ref: str = Field(description="e.g. osm:way/123")
    name: str | None
    distance_m: float = Field(ge=0, description="from the warped POI to the feature's extent (0 inside it)")
    height_m: float | None = Field(default=None, description="a surveyed point's height (a height match)")


class DiffEntry(BaseModel):
    """One old POI (`poi_id` set) or one modern feature with no old counterpart (`new_in_modern`, `poi_id` None)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    status: DiffStatus
    highlight_priority: Priority | None = Field(description="set for missing_in_modern only")
    lonlat: LonLat
    poi_id: str | None
    uncertainty_radius_m: float | None = Field(description="the POI's search radius from stage 3")
    label: str | None = Field(description="as printed (old POI) or the modern name (new_in_modern)")
    icon_class: IconClass | None
    icon_group: IconGroup | None
    description: str | None = Field(description="stage 2's description of what is drawn there")
    review_status: ReviewStatus | None = Field(description="stage 2's: needs_review = the detection is unconfirmed")
    match_kind: MatchKind | None
    match: ModernMatch | None = Field(description="the matched feature, the control point's feature, or for a "
                                      "new_in_modern entry the feature itself")  # fmt: skip
    nearest_same_kind_m: float | None = Field(description="distance to the nearest modern feature of its kind")
    reason: str | None = Field(description="why unclear")
    mapped_within_1km: int | None = Field(
        default=None, description="missing only: modern features of a mapped kind within 1 km (OSM's density here)"
    )
    likely_osm_gap: bool = Field(
        default=False, description="missing only, OSM sparse around it: more likely unmapped than lost (rural areas)"
    )
    weak_match: bool = Field(
        default=False,
        description="a building or site matched only by kind, far out in its radius: ~30 % chance, possibly lost",
    )
    symbol_check: SymbolCheck | None = Field(
        default=None, description="what the old sheet shows at a place stage 4 would list; None = not checked"
    )
    read_as: IconClass | None = Field(
        default=None, description="stage 2's class when the check found another kind's symbol (icon_class is that)"
    )


class MapDiff(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source_ref: str
    title: str
    edition_year: int
    asset_content_hash: str
    georeference_content_hash: str = Field(description="sha256 of the GeoreferencedMap file it was built from")
    map_quality: Quality
    footprint_lonlat: list[LonLat] = Field(description="the map's area today (frame, else image), closed ring")
    entries: list[DiffEntry]
    modern_source: str = Field(description="the modern layer, e.g. kansai-261221.osm.pbf")
    diffed_at: datetime
    stage_version: str
