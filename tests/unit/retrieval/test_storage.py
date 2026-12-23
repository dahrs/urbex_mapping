from __future__ import annotations

import dataclasses
import io
from pathlib import Path

import pytest
from PIL import Image, UnidentifiedImageError

from tests.fakes import FIXTURES
from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME, CatalogueExtent, RawMapAsset
from urbex_mapping.retrieval.models import AssetRef, FetchedImage
from urbex_mapping.retrieval.storage import AssetStore

JPEG = (FIXTURES / "retrieval" / "ndl" / "page_1118645_R0000005_96px.jpg").read_bytes()


def _ref(source_ref: str) -> AssetRef:
    return AssetRef(
        source_ref=source_ref,
        source_item_id="test:item",
        page_index=0,
        title="test map",
        edition_year=1928,
        source_url=f"https://example.org/{source_ref}.jpg",
        license_note="public domain (test)",
        georeference=None,
    )


def _png(color: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (4, 3), color).save(out, format="PNG")
    return out.getvalue()


def test_asset_store_add_writes_image_and_manifest(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    asset = store.add(_ref("a"), FetchedImage(JPEG, "image/jpeg"), source="test", stage_version="retrieval/test@1")

    assert asset is not None
    assert (tmp_path / asset.local_path).read_bytes() == JPEG
    assert (asset.width, asset.height) == Image.open(io.BytesIO(JPEG)).size
    manifest_lines = (tmp_path / MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
    assert [RawMapAsset.model_validate_json(line) for line in manifest_lines] == [asset]


def test_asset_store_reload_remembers_stored_refs(tmp_path: Path) -> None:
    asset = AssetStore(tmp_path).add(_ref("a"), FetchedImage(_png("red"), "image/png"), source="t", stage_version="1")

    reloaded = AssetStore(tmp_path)
    assert reloaded.knows("a")
    assert reloaded.assets() == [asset]


def test_asset_store_add_skips_duplicate_content_and_remembers_its_ref(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    store.add(_ref("a"), FetchedImage(_png("red"), "image/png"), source="t", stage_version="1")

    assert store.add(_ref("b"), FetchedImage(_png("red"), "image/png"), source="t", stage_version="1") is None
    assert len(store.assets()) == 1
    assert AssetStore(tmp_path).knows("b")


def test_asset_store_add_rejects_already_stored_ref(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    store.add(_ref("a"), FetchedImage(_png("red"), "image/png"), source="t", stage_version="1")
    with pytest.raises(ValueError):
        store.add(_ref("a"), FetchedImage(_png("blue"), "image/png"), source="t", stage_version="1")


def test_asset_store_add_rejects_unsupported_mime_type(tmp_path: Path) -> None:
    with pytest.raises(ValueError):
        AssetStore(tmp_path).add(_ref("a"), FetchedImage(b"%PDF", "application/pdf"), source="t", stage_version="1")


def test_asset_store_add_rejects_body_that_is_not_an_image(tmp_path: Path) -> None:
    store = AssetStore(tmp_path)
    with pytest.raises(UnidentifiedImageError):
        store.add(_ref("a"), FetchedImage(b"<html>error</html>", "image/png"), source="t", stage_version="1")
    assert not store.knows("a")


def test_asset_store_add_keeps_the_catalogue_extent(tmp_path: Path) -> None:
    extent = CatalogueExtent(bounds_lonlat=(135.75, 34.9, 135.875, 35.0), datum="tokyo")
    ref = dataclasses.replace(_ref("a"), catalogue_extent=extent)
    asset = AssetStore(tmp_path).add(ref, FetchedImage(JPEG, "image/jpeg"), source="t", stage_version="1")

    assert asset is not None and asset.catalogue_extent == extent
    assert AssetStore(tmp_path).assets()[0].catalogue_extent == extent
