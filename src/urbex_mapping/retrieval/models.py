"""Stage-1 data: what a source discovers (AssetRef), what it downloads, and the stored RawMapAsset (spec §1)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field


class SourceGeoreference(BaseModel):
    """Alignment a source already provides for an image (e.g. web-map tiles)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    crs: str = Field(description="CRS of the image's pixel grid, e.g. EPSG:3857")
    bounds_lonlat: tuple[float, float, float, float] = Field(description="west, south, east, north in WGS84")


@dataclass(frozen=True)
class AssetRef:
    """One image a source can fetch, known from discovery alone (no download yet)."""

    source_ref: str
    source_item_id: str
    page_index: int | None
    title: str
    edition_year: int
    source_url: str
    license_note: str
    georeference: SourceGeoreference | None


@dataclass(frozen=True)
class FetchedImage:
    body: bytes
    mime_type: str


class RawMapAsset(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    source: str
    source_ref: str
    source_item_id: str
    page_index: int | None
    title: str
    edition_year: int
    source_url: str
    license_note: str = Field(min_length=1)
    georeference: SourceGeoreference | None
    local_path: Path = Field(description="relative to the raw-data dir")
    content_hash: str
    mime_type: str
    width: int
    height: int
    retrieved_at: datetime
    stage_version: str
