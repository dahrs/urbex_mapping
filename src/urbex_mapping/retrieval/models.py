"""Stage-1-internal data: what a source discovers (AssetRef) and what it downloads (FetchedImage)."""

from __future__ import annotations

from dataclasses import dataclass, field

from urbex_mapping.contracts.raw_map_asset import CatalogueExtent, SourceGeoreference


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
    # Keyword-only with a default, so site refs can add their own required fields after it.
    catalogue_extent: CatalogueExtent | None = field(default=None, kw_only=True)


@dataclass(frozen=True)
class FetchedImage:
    body: bytes
    mime_type: str
