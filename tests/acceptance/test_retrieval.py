"""Stage 1 end to end per source: discover -> fetch -> store, then a re-run that must download nothing (spec §1)."""

from __future__ import annotations

import io
from pathlib import Path

from PIL import Image

from tests.fakes import FIXTURES, KYOTO_LONLAT, FakeFetcher, register_konjaku_catalog, register_tile_chain, tile_url
from urbex_mapping.common.geo import BBox
from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME, RawMapAsset
from urbex_mapping.retrieval.base import retrieve
from urbex_mapping.retrieval.sites.konjaku import BLOCK_TILES, KonjakuSource
from urbex_mapping.retrieval.sites.ndl import SRU_URL, NdlSource
from urbex_mapping.retrieval.storage import AssetStore


def _manifest(raw_dir: Path) -> list[RawMapAsset]:
    lines = (raw_dir / MANIFEST_NAME).read_text(encoding="utf-8").splitlines()
    return [RawMapAsset.model_validate_json(line) for line in lines]


def test_ndl_retrieval_stores_each_public_page_once(tmp_path: Path) -> None:
    jpeg = (FIXTURES / "retrieval" / "ndl" / "page_1118645_R0000005_96px.jpg").read_bytes()
    reencoded = io.BytesIO()
    Image.open(io.BytesIO(jpeg)).save(reencoded, format="JPEG", quality=50)
    fake = FakeFetcher()
    fake.add_prefix(f"{SRU_URL}?", (FIXTURES / "retrieval" / "ndl" / "sru_one_public_one_restricted.xml").read_bytes())
    fake.add(
        "https://dl.ndl.go.jp/api/iiif/1118645/manifest.json",
        (FIXTURES / "retrieval" / "ndl" / "manifest_1118645_two_pages.json").read_bytes(),
    )
    fake.add("https://dl.ndl.go.jp/api/iiif/1118645/R0000001/full/full/0/default.jpg", jpeg, "image/jpeg")
    fake.add(
        "https://dl.ndl.go.jp/api/iiif/1118645/R0000002/full/full/0/default.jpg", reencoded.getvalue(), "image/jpeg"
    )
    raw_dir = tmp_path / "raw"

    report = retrieve(NdlSource(fake, max_edition_year=1936), AssetStore(raw_dir))

    assets = _manifest(raw_dir)
    assert report.stored == 2
    assert [a.page_index for a in assets] == [0, 1]
    assert all((raw_dir / a.local_path).is_file() and a.georeference is None for a in assets)

    image_requests_before = [url for url in fake.requested if "/full/full/" in url]
    rerun = retrieve(NdlSource(fake, max_edition_year=1936), AssetStore(raw_dir))
    assert (rerun.stored, rerun.already_known) == (0, 2)
    assert [url for url in fake.requested if "/full/full/" in url] == image_requests_before


def test_konjaku_retrieval_stores_georeferenced_block_mosaic(tmp_path: Path) -> None:
    fake = FakeFetcher()
    register_konjaku_catalog(fake)
    block_x, block_y = register_tile_chain(fake, "keihansin", "00", KYOTO_LONLAT)
    tile = (FIXTURES / "retrieval" / "konjaku" / "tile_keihansin_00_z16_57484_39578.png").read_bytes()
    fake.add(tile_url("keihansin", "00", 16, block_x * BLOCK_TILES + 3, block_y * BLOCK_TILES + 4), tile, "image/png")
    raw_dir = tmp_path / "raw"
    area = BBox(135.76, 35.00, 135.78, 35.02)

    def run() -> int:
        source = KonjakuSource(fake, raw_dir / "konjaku_tiles", max_edition_year=1936, datasets={"keihansin"})
        return retrieve(source, AssetStore(raw_dir), region=area).stored

    assert run() == 1
    (asset,) = _manifest(raw_dir)
    assert asset.mime_type == "image/png"
    assert (asset.width, asset.height) == (4096, 4096)
    assert asset.georeference is not None and asset.georeference.crs == "EPSG:3857"
    assert "今昔マップ on the web" in asset.license_note

    requests_before = len(fake.requested)
    assert run() == 0
    # Only the catalog page is fetched again; every tile and probe comes from the on-disk cache.
    assert len(fake.requested) == requests_before + 1
