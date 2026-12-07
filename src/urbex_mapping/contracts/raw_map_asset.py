"""Stage 1's output (spec §1): one RawMapAsset per stored image, listed in `<raw dir>/manifest.jsonl`."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

MANIFEST_NAME = "manifest.jsonl"


class SourceGeoreference(BaseModel):
    """Alignment a source already provides for an image (e.g. web-map tiles)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    crs: str = Field(description="CRS of the image's pixel grid, e.g. EPSG:3857")
    bounds_lonlat: tuple[float, float, float, float] = Field(description="west, south, east, north in WGS84")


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


def read_raw_assets(raw_dir: Path) -> list[RawMapAsset]:
    """Every asset in the manifest, in the order stored; empty if nothing was retrieved yet."""
    manifest = raw_dir / MANIFEST_NAME
    if not manifest.exists():
        return []
    return [RawMapAsset.model_validate_json(line) for line in manifest.read_text(encoding="utf-8").splitlines()]
