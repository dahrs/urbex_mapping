from __future__ import annotations

import io
import json
from collections.abc import Sequence
from pathlib import Path

import pytest
from PIL import Image

from tests.fakes import FIXTURES, FakeFetcher, FakeLlm
from urbex_mapping.common.geo import BBox
from urbex_mapping.retrieval.sites.stanford import (
    INDEX_URL,
    MARGIN_REGIONS,
    MarginDater,
    StanfordSource,
    parse_index_feature,
)

_DIR = FIXTURES / "retrieval" / "stanford"
INDEX = (_DIR / "index_map_three_sheets.geojson").read_bytes()
MANIFEST = (_DIR / "manifest_xk687yp0207.json").read_bytes()
SERVICE = "https://stacks.stanford.edu/image/iiif/xk687yp0207%2Fxk687yp0207_00_0001"
KYOTO = BBox(135.6, 34.8, 136.0, 35.15)
NOTE = "大正十一年測圖昭和二年修正測圖同六年部分修正測圖"  # the sheet's real left-margin note


def _jpeg() -> bytes:
    buffer = io.BytesIO()
    Image.new("L", (8, 8), 200).save(buffer, "JPEG")
    return buffer.getvalue()


def _fetcher() -> FakeFetcher:
    fake = FakeFetcher()
    fake.add(INDEX_URL.format(druid="vg110sk2602"), INDEX, "application/json")
    fake.add("https://purl.stanford.edu/xk687yp0207/iiif/manifest", MANIFEST, "application/json")
    fake.add("https://purl.stanford.edu/jd094qj9665/iiif/manifest", MANIFEST, "application/json")
    fake.add_prefix(SERVICE + "/", _jpeg(), "image/jpeg")
    return fake


def _llm(notes: Sequence[str] = (NOTE,)) -> FakeLlm:
    return FakeLlm(lambda text, images: json.dumps({"notes": list(notes)}, ensure_ascii=False))


def _source(tmp_path: Path, fetcher: FakeFetcher, llm: FakeLlm, *, max_year: int = 1936) -> StanfordSource:
    return StanfordSource(
        fetcher, tmp_path / "cache", MarginDater(llm, fetcher, tmp_path / "cache" / "dates"), max_edition_year=max_year
    )


def test_parse_index_feature_reads_bounds_and_skips_unscanned_sheets() -> None:
    features = json.loads(INDEX)["features"]
    sheets = [parse_index_feature(f) for f in features]
    assert sheets[1] is None  # 京都近傍 8: not scanned
    kyoto = sheets[2]
    assert kyoto is not None
    assert (kyoto.record_id, kyoto.label, kyoto.series_title) == (
        "xk687yp0207",
        "京都近傍 7",
        "二万五千分一地形圖 京都近傍",
    )
    assert kyoto.bounds.as_tuple() == pytest.approx((135.752778, 34.9166665, 135.877778, 35.0))
    assert kyoto.manifest_url == "https://purl.stanford.edu/xk687yp0207/iiif/manifest"


def test_stanford_discover_dates_each_sheet_from_its_margin_and_filters_by_region(tmp_path: Path) -> None:
    fetcher, llm = _fetcher(), _llm()
    refs = list(_source(tmp_path, fetcher, llm).discover(KYOTO))

    assert [r.source_ref for r in refs] == ["stanford:xk687yp0207"]
    ref = refs[0]
    assert ref.edition_year == 1931  # the latest year in the note (昭和六年 partial revision)
    assert ref.title == "二万五千分一地形圖 京都近傍 7"
    assert ref.image_url == f"{SERVICE}/full/7320,/0/default.jpg" == ref.source_url
    assert "publicdomain" in ref.license_note and "purl.stanford.edu/xk687yp0207" in ref.license_note
    assert ref.page_index is None and ref.georeference is None
    assert ref.catalogue_extent is not None and ref.catalogue_extent.datum == "tokyo"  # the index's frame corners
    assert ref.catalogue_extent.bounds_lonlat == pytest.approx((135.752778, 34.9166665, 135.877778, 35.0))
    margins = [u for u in fetcher.requested if "/pct:" in u]
    assert margins == [f"{SERVICE}/{region}/1318,/0/default.jpg" for region in MARGIN_REGIONS]
    assert len(llm.calls) == 1


def test_stanford_discover_caches_index_manifests_and_dates(tmp_path: Path) -> None:
    fetcher, llm = _fetcher(), _llm()
    list(_source(tmp_path, fetcher, llm).discover(KYOTO))
    fetcher.requested.clear()
    again = list(_source(tmp_path, fetcher, llm).discover(KYOTO))
    assert [r.edition_year for r in again] == [1931]
    assert fetcher.requested == [] and len(llm.calls) == 1


def test_stanford_discover_skips_a_sheet_past_the_cutoff(tmp_path: Path) -> None:
    llm = _llm(["昭和十二年修正測圖"])
    assert list(_source(tmp_path, _fetcher(), llm).discover(KYOTO)) == []


def test_stanford_discover_skips_a_sheet_whose_date_cannot_be_read(tmp_path: Path) -> None:
    assert list(_source(tmp_path / "a", _fetcher(), _llm(["??十?年測圖"])).discover(KYOTO)) == []
    assert list(_source(tmp_path / "b", _fetcher(), _llm([])).discover(KYOTO)) == []  # no note at all


def test_stanford_discover_without_region_lists_every_scanned_sheet(tmp_path: Path) -> None:
    refs = list(_source(tmp_path, _fetcher(), _llm()).discover(None))
    assert sorted(r.source_ref for r in refs) == ["stanford:jd094qj9665", "stanford:xk687yp0207"]


def test_margin_dater_rejects_an_unparseable_reply_without_caching_it(tmp_path: Path) -> None:
    fetcher = _fetcher()
    dater = MarginDater(FakeLlm(lambda t, i: "I could not find a date."), fetcher, tmp_path / "dates")
    with pytest.raises(ValueError, match="no JSON object"):
        dater.edition_year("xk687yp0207", SERVICE, 7320)
    assert not (tmp_path / "dates").exists()


def test_stanford_fetch_downloads_the_image(tmp_path: Path) -> None:
    fetcher = _fetcher()
    source = _source(tmp_path, fetcher, _llm())
    ref = next(iter(source.discover(KYOTO)))
    image = source.fetch(ref)
    assert image.mime_type == "image/jpeg" and image.body == _jpeg()
