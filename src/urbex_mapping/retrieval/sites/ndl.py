"""NDL Digital Collections: internet-public army survey topographic maps (陸地測量部 地形図).

Discovery uses the NDL Search SRU API; images come from the IIIF Image API (`dl.ndl.go.jp/api/iiif/`,
explicitly allowed by robots.txt). Only items NDL serves publicly carry a IIIF manifest link in
their catalog record — the rest are viewable on NDL premises only (ROADMAP §6.1). The catalog has
no coordinates, so a region filter can't be applied here.
"""

from __future__ import annotations

import json
import logging
import re
import xml.etree.ElementTree as ET
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any, ClassVar
from urllib.parse import urlencode

from urbex_mapping.common.geo import BBox
from urbex_mapping.common.http import Fetcher
from urbex_mapping.retrieval.base import MapSource
from urbex_mapping.retrieval.models import AssetRef, FetchedImage

log = logging.getLogger(__name__)

SRU_URL = "https://ndlsearch.ndl.go.jp/api/sru"
SRU_QUERY = 'dpid="ndl-dl" AND creator="陸地測量部" AND title="地形図"'
_PAGE_SIZE = 200
_SRW_NS = {"srw": "http://www.loc.gov/zing/srw/"}
_DCTERMS = "{http://purl.org/dc/terms/}"
_MANIFEST_URL_RE = re.compile(r"https://dl\.ndl\.go\.jp/api/iiif/(\d+)/manifest\.json")
_YEAR_RE = re.compile(r"1[89]\d\d")


@dataclass(frozen=True)
class NdlRecord:
    """A catalog record for an internet-public digitized item."""

    pid: str
    title: str
    year: int
    manifest_url: str


@dataclass(frozen=True)
class NdlPageRef(AssetRef):
    image_url: str


class NdlSource(MapSource[NdlPageRef]):
    name: ClassVar[str] = "ndl"
    version: ClassVar[str] = "1"

    def __init__(self, fetcher: Fetcher, *, max_edition_year: int) -> None:
        self._fetcher = fetcher
        self._max_edition_year = max_edition_year

    def discover(self, region: BBox | None) -> Iterator[NdlPageRef]:
        if region is not None:
            log.info("ndl: catalog records have no coordinates, region filter not applied")
        for record in self._public_records():
            if record.year > self._max_edition_year:
                log.debug("ndl: skipping pid=%s, edition %d is past the cutoff", record.pid, record.year)
                continue
            yield from self._pages(record)

    def fetch(self, ref: NdlPageRef) -> FetchedImage:
        response = self._fetcher.get(ref.image_url).expect_ok()
        return FetchedImage(response.body, response.content_type)

    def _public_records(self) -> Iterator[NdlRecord]:
        start = 1
        while True:
            params = {
                "operation": "searchRetrieve",
                "recordSchema": "dcndl",
                "query": SRU_QUERY,
                "startRecord": start,
                "maximumRecords": _PAGE_SIZE,
            }
            root = ET.fromstring(self._fetcher.get(f"{SRU_URL}?{urlencode(params)}").expect_ok().body)
            records = root.findall(".//srw:record", _SRW_NS)
            for record in records:
                parsed = parse_sru_record(record)
                if parsed is not None:
                    yield parsed
            total = int(root.findtext("srw:numberOfRecords", default="0", namespaces=_SRW_NS))
            start += len(records)
            if not records or start > total:
                return

    def _pages(self, record: NdlRecord) -> Iterator[NdlPageRef]:
        manifest: dict[str, Any] = json.loads(self._fetcher.get(record.manifest_url).expect_ok().body)
        license_note = _license_note(manifest, record)
        canvases: list[dict[str, Any]] = manifest["sequences"][0]["canvases"]
        for index, canvas in enumerate(canvases):
            service_id: str = canvas["images"][0]["resource"]["service"]["@id"]
            image_url = f"{service_id}/full/full/0/default.jpg"
            yield NdlPageRef(
                source_ref=f"ndl:{record.pid}:{index}",
                source_item_id=f"ndl:{record.pid}",
                page_index=index,
                title=record.title,
                edition_year=record.year,
                source_url=image_url,
                license_note=license_note,
                georeference=None,
                image_url=image_url,
            )


def parse_sru_record(record: ET.Element) -> NdlRecord | None:
    """Extract an NdlRecord from one SRU <record>; None if the item isn't internet-public or has no year."""
    packed = record.findtext("srw:recordData", default="", namespaces=_SRW_NS)
    manifest_match = _MANIFEST_URL_RE.search(packed)
    if manifest_match is None:
        return None
    # recordData holds the dcndl RDF as an escaped string, so it's parsed a second time.
    rdf = ET.fromstring(packed)
    title = (rdf.findtext(f".//{_DCTERMS}title") or "").strip()
    # dcterms:issued is the normalized Western year; dcterms:date is free text such as "昭和3".
    date = (rdf.findtext(f".//{_DCTERMS}issued") or "") + " " + (rdf.findtext(f".//{_DCTERMS}date") or "")
    year_match = _YEAR_RE.search(date)
    if year_match is None:
        log.debug("ndl: skipping pid=%s, no parseable year in %r", manifest_match.group(1), date)
        return None
    return NdlRecord(
        pid=manifest_match.group(1), title=title, year=int(year_match.group()), manifest_url=manifest_match.group()
    )


def _license_note(manifest: dict[str, Any], record: NdlRecord) -> str:
    metadata: list[dict[str, Any]] = manifest.get("metadata", [])
    rights = next((str(entry["value"]) for entry in metadata if entry.get("label") == "Access Restrictions"), "unknown")
    return (
        f"NDL Digital Collections, rights: {rights} (terms: {manifest.get('license', 'n/a')}); "
        f"attribution: {manifest.get('attribution', 'n/a')}; item: {record.manifest_url}"
    )
