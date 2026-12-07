from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import FIXTURES, KYOTO_LONLAT, FakeFetcher, register_konjaku_catalog, register_tile_chain, tile_url
from urbex_mapping.common.geo import BBox, tile_bounds
from urbex_mapping.retrieval.sites.konjaku import (
    BLOCK_TILES,
    TILE_PX,
    KonjakuBlockRef,
    KonjakuSource,
    TileCache,
    parse_catalog,
)

CATALOG_HTML = (FIXTURES / "retrieval" / "konjaku" / "tilemapservice.html").read_text(encoding="utf-8")
KYOTO_AREA = BBox(135.76, 35.00, 135.78, 35.02)


def _png(color: str) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (TILE_PX, TILE_PX), color).save(out, format="PNG")
    return out.getvalue()


def _source(fake: FakeFetcher, tmp_path: Path, datasets: set[str] | None = None) -> KonjakuSource:
    return KonjakuSource(fake, tmp_path / "tiles", max_edition_year=1936, datasets=datasets)


def test_parse_catalog_reads_every_dataset_and_era() -> None:
    eras = parse_catalog(CATALOG_HTML)
    assert len({era.dataset for era in eras}) == 59
    assert len(eras) == 318
    keihansin_1922 = next(era for era in eras if era.dataset == "keihansin" and era.era == "00")
    assert (keihansin_1922.year_start, keihansin_1922.year_end) == (1922, 1923)


def test_parse_catalog_handles_rows_with_missing_closing_td() -> None:
    nagano = [era for era in parse_catalog(CATALOG_HTML) if era.dataset == "nagano"]
    assert nagano[0].era_label == "1912年"
    assert nagano[0].year_end == 1912


def test_parse_catalog_rejects_page_without_dataset_table() -> None:
    with pytest.raises(ValueError):
        parse_catalog("<html><table><tr><td>something else</td></tr></table></html>")


def test_konjaku_era_max_zoom_is_15_for_kanto_and_tohoku_pacific_coast() -> None:
    zooms = {era.dataset: era.max_zoom for era in parse_catalog(CATALOG_HTML)}
    assert (zooms["kanto"], zooms["tohoku_pacific_coast"], zooms["keihansin"]) == (15, 15, 16)


def test_konjaku_source_eras_keeps_only_editions_up_to_cutoff(tmp_path: Path) -> None:
    fake = FakeFetcher()
    register_konjaku_catalog(fake)
    eras = _source(fake, tmp_path, {"keihansin"}).eras()
    assert [era.era for era in eras] == ["2man", "00", "01"]
    assert all(era.year_end <= 1936 for era in eras)


def test_konjaku_source_eras_rejects_unknown_dataset(tmp_path: Path) -> None:
    fake = FakeFetcher()
    register_konjaku_catalog(fake)
    with pytest.raises(ValueError, match="atlantis"):
        _source(fake, tmp_path, {"atlantis"}).eras()


def test_konjaku_source_discover_follows_existing_tiles_down_to_block_level(tmp_path: Path) -> None:
    fake = FakeFetcher()
    register_konjaku_catalog(fake)
    block = register_tile_chain(fake, "keihansin", "00", KYOTO_LONLAT)

    refs = list(_source(fake, tmp_path, {"keihansin"}).discover(KYOTO_AREA))

    assert len(refs) == 1
    ref = refs[0]
    assert (ref.era, ref.zoom, ref.block_x, ref.block_y) == ("00", 16, *block)
    assert ref.georeference is not None
    assert ref.georeference.bounds_lonlat == tile_bounds(*block, 12).as_tuple()
    assert ref.edition_year == 1923


def test_konjaku_source_fetch_places_tiles_by_xyz_position(tmp_path: Path) -> None:
    fake = FakeFetcher()
    ref = KonjakuBlockRef("r", "i", None, "t", 1923, "u", "l", None, "keihansin", "00", 16, 3592, 1622)
    x0, y0 = 3592 * BLOCK_TILES, 1622 * BLOCK_TILES
    fake.add(tile_url("keihansin", "00", 16, x0, y0), _png("red"), "image/png")
    fake.add(tile_url("keihansin", "00", 16, x0 + 15, y0 + 1), _png("blue"), "image/png")

    image = _source(fake, tmp_path).fetch(ref)

    assert image is not None
    mosaic = Image.open(io.BytesIO(image.body))
    assert mosaic.size == (BLOCK_TILES * TILE_PX, BLOCK_TILES * TILE_PX)
    assert mosaic.getpixel((10, 10)) == (255, 0, 0)
    assert mosaic.getpixel((15 * TILE_PX + 10, TILE_PX + 10)) == (0, 0, 255)
    assert mosaic.getpixel((5 * TILE_PX, 5 * TILE_PX)) == (255, 255, 255)


def test_konjaku_source_fetch_returns_none_when_block_has_no_tiles(tmp_path: Path) -> None:
    ref = KonjakuBlockRef("r", "i", None, "t", 1923, "u", "l", None, "keihansin", "00", 16, 1, 1)
    assert _source(FakeFetcher(), tmp_path).fetch(ref) is None


def test_tile_cache_never_requests_a_tile_twice_including_404s(tmp_path: Path) -> None:
    fake = FakeFetcher()
    fake.add(tile_url("keihansin", "00", 12, 10, 20), _png("red"), "image/png")
    cache = TileCache(fake, tmp_path)

    first = (cache.get("keihansin", "00", 12, 10, 20), cache.get("keihansin", "00", 12, 10, 21))
    second = (cache.get("keihansin", "00", 12, 10, 20), TileCache(fake, tmp_path).get("keihansin", "00", 12, 10, 21))

    assert first == second == (_png("red"), None)
    assert len(fake.requested) == 2
