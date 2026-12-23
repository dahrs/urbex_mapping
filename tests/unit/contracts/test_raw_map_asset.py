from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import ValidationError

from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME, RawMapAsset, SourceGeoreference, read_raw_assets


def _asset(source_ref: str) -> RawMapAsset:
    return RawMapAsset(
        source="test",
        source_ref=source_ref,
        source_item_id="test:item",
        page_index=None,
        title="t",
        edition_year=1923,
        source_url="https://example.org/x",
        license_note="public domain",
        georeference=SourceGeoreference(crs="EPSG:3857", bounds_lonlat=(135.0, 34.0, 136.0, 35.0)),
        local_path=Path("images/ab/ab.png"),
        content_hash="ab",
        mime_type="image/png",
        width=1,
        height=1,
        retrieved_at=datetime(2026, 12, 6, tzinfo=UTC),
        stage_version="retrieval/test@1",
    )


def test_read_raw_assets_empty_when_no_manifest(tmp_path: Path) -> None:
    assert read_raw_assets(tmp_path) == []


def test_read_raw_assets_round_trips_in_stored_order(tmp_path: Path) -> None:
    assets = [_asset("test:1"), _asset("test:2")]
    (tmp_path / MANIFEST_NAME).write_text("".join(a.model_dump_json() + "\n" for a in assets), encoding="utf-8")
    assert read_raw_assets(tmp_path) == assets


def test_raw_map_asset_rejects_unknown_fields() -> None:
    with pytest.raises(ValidationError):
        RawMapAsset.model_validate({**_asset("test:1").model_dump(), "surprise": 1})


def test_raw_map_asset_stored_before_the_catalogue_extent_field_still_reads(tmp_path: Path) -> None:
    line = _asset("test:1").model_dump_json(exclude={"catalogue_extent"})
    (tmp_path / MANIFEST_NAME).write_text(line + "\n", encoding="utf-8")
    assert read_raw_assets(tmp_path)[0].catalogue_extent is None
