from __future__ import annotations

import xml.etree.ElementTree as ET

from tests.fakes import FIXTURES, FakeFetcher
from urbex_mapping.common.geo import BBox
from urbex_mapping.retrieval.sites.ndl import SRU_URL, NdlSource, parse_sru_record

SRU_XML = (FIXTURES / "retrieval" / "ndl" / "sru_one_public_one_restricted.xml").read_bytes()
MANIFEST_URL = "https://dl.ndl.go.jp/api/iiif/1118645/manifest.json"
MANIFEST = (FIXTURES / "retrieval" / "ndl" / "manifest_1118645_two_pages.json").read_bytes()
JPEG = (FIXTURES / "retrieval" / "ndl" / "page_1118645_R0000005_96px.jpg").read_bytes()


def _records() -> list[ET.Element]:
    return ET.fromstring(SRU_XML).findall(".//{http://www.loc.gov/zing/srw/}record")


def _fake() -> FakeFetcher:
    fake = FakeFetcher()
    fake.add_prefix(f"{SRU_URL}?", SRU_XML, "application/xml")
    fake.add(MANIFEST_URL, MANIFEST, "application/json")
    fake.add_prefix("https://dl.ndl.go.jp/api/iiif/1118645/R", JPEG, "image/jpeg")
    return fake


def test_parse_sru_record_skips_item_not_public_online() -> None:
    restricted, _ = _records()
    assert parse_sru_record(restricted) is None


def test_parse_sru_record_reads_western_year_not_japanese_era_text() -> None:
    _, public = _records()
    record = parse_sru_record(public)
    assert record is not None
    # The record's free-text date is "昭和3"; the normalized dcterms:issued year must win.
    assert (record.pid, record.year, record.manifest_url) == ("1118645", 1928, MANIFEST_URL)
    assert "京都近郊" in record.title


def test_ndl_source_discover_yields_one_ref_per_manifest_page() -> None:
    refs = list(NdlSource(_fake(), max_edition_year=1936).discover(None))

    assert [ref.source_ref for ref in refs] == ["ndl:1118645:0", "ndl:1118645:1"]
    assert refs[0].image_url == "https://dl.ndl.go.jp/api/iiif/1118645/R0000001/full/full/0/default.jpg"
    assert all(ref.source_item_id == "ndl:1118645" and ref.edition_year == 1928 for ref in refs)
    assert "PDM" in refs[0].license_note


def test_ndl_source_discover_drops_editions_past_cutoff_without_fetching_manifest() -> None:
    fake = _fake()
    assert list(NdlSource(fake, max_edition_year=1927).discover(None)) == []
    assert MANIFEST_URL not in fake.requested


def test_ndl_source_discover_ignores_region_since_catalog_has_no_coordinates() -> None:
    refs = list(NdlSource(_fake(), max_edition_year=1936).discover(BBox(0, 0, 1, 1)))
    assert len(refs) == 2


def test_ndl_source_fetch_downloads_page_image() -> None:
    source = NdlSource(_fake(), max_edition_year=1936)
    ref = next(iter(source.discover(None)))
    image = source.fetch(ref)
    assert (image.body, image.mime_type) == (JPEG, "image/jpeg")
