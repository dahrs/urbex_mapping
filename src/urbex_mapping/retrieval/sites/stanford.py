"""Stanford Libraries: Japanese army survey sheets (Gaihōzu) scanned at ~14,600 px, public domain.

Discovery reads a series' index map (`stacks.stanford.edu/file/druid:<index>/index_map.geojson`: every
sheet with its bounds, record id and IIIF manifest; EarthWorks/SearchWorks search sits behind a bot
check, the index files do not). Images come from the IIIF Image API at `width_px` (default half size:
names stay ~20–30 px tall, above stage 2's reading cliff — spike 04).

The catalogue only dates the whole series (1915–1942), and a sheet printed from 1937 on may carry
wartime falsifications (ROADMAP §6.1), so each sheet is dated from its own margin note
(大正十一年測圖昭和二年修正測圖同六年部分修正測圖): `MarginDater` sends the side margins to the LLM,
which transcribes the note; code turns it into years (`common.japanese_dates`) and the latest is the
edition year (spec §1). No readable year → the sheet is skipped, never guessed. The index bounds are
the printed frame corners in the Tokyo datum (京都近傍 7: within ~10 m of the printed degrees), stored
as the asset's catalogue extent for stage 3. Index, manifests and
dates are cached under the source's cache dir, so each is fetched or asked once.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, ClassVar

from pydantic import BaseModel

from urbex_mapping.common.claude_cli import LlmClient, parse_json_object
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.http import Fetcher
from urbex_mapping.common.japanese_dates import years_in
from urbex_mapping.contracts.raw_map_asset import CatalogueExtent
from urbex_mapping.retrieval.base import MapSource
from urbex_mapping.retrieval.models import AssetRef, FetchedImage

log = logging.getLogger(__name__)

INDEX_URL = "https://stacks.stanford.edu/file/druid:{druid}/index_map.geojson"
# 二万五千分一地形圖 (1:25,000), Japan, 1915–1942: 1122 sheets, 652 scanned (2026-12-17).
DEFAULT_INDEX_DRUIDS = ("vg110sk2602",)
DEFAULT_WIDTH_PX = 7320
# Side margins as IIIF regions (percent x, y, w, h), each cut in three so the model sees the small
# vertical print at ~0.8× instead of shrunk to fit one tall strip.
MARGIN_REGIONS = tuple(f"pct:{x},{y},18,34" for x in (0, 82) for y in (0, 33, 66))
_PROMPT = Path(__file__).resolve().parents[1] / "prompts" / "margin_dates.md"


class _DatesReply(BaseModel):
    notes: list[str]


@dataclass(frozen=True)
class StanfordSheet:
    """One scanned sheet from an index map."""

    record_id: str
    label: str  # 京都近傍 7
    series_title: str  # 二万五千分一地形圖 京都近傍
    bounds: BBox
    manifest_url: str


@dataclass(frozen=True)
class StanfordSheetRef(AssetRef):
    image_url: str


class MarginDater:
    """The latest year printed in a sheet's date note, or None if none can be read."""

    def __init__(self, llm: LlmClient, fetcher: Fetcher, cache_dir: Path) -> None:
        self._llm = llm
        self._fetcher = fetcher
        self._cache_dir = cache_dir

    def notes(self, record_id: str, image_service: str, width_px: int) -> list[str]:
        path = self._cache_dir / f"{record_id}.json"
        if path.exists():
            cached = _DatesReply.model_validate_json(path.read_text("utf-8"))
            return cached.notes
        chunk_px = round(width_px * 0.18)
        images = [
            self._fetcher.get(f"{image_service}/{region}/{chunk_px},/0/default.jpg").expect_ok().body
            for region in MARGIN_REGIONS
        ]
        reply = self._llm.ask(_PROMPT.read_text(encoding="utf-8"), images)
        parsed = _DatesReply.model_validate(parse_json_object(reply.text))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(parsed.model_dump_json(), "utf-8")
        return parsed.notes

    def edition_year(self, record_id: str, image_service: str, width_px: int) -> int | None:
        years = [y for note in self.notes(record_id, image_service, width_px) for y in years_in(note)]
        return max(years) if years else None


class StanfordSource(MapSource[StanfordSheetRef]):
    name: ClassVar[str] = "stanford"
    version: ClassVar[str] = "2"

    def __init__(
        self,
        fetcher: Fetcher,
        cache_dir: Path,
        dater: MarginDater,
        *,
        max_edition_year: int,
        index_druids: tuple[str, ...] = DEFAULT_INDEX_DRUIDS,
        width_px: int = DEFAULT_WIDTH_PX,
    ) -> None:
        self._fetcher = fetcher
        self._cache_dir = cache_dir
        self._dater = dater
        self._max_edition_year = max_edition_year
        self._index_druids = index_druids
        self._width_px = width_px

    def sheets(self, region: BBox | None) -> list[StanfordSheet]:
        """Scanned sheets overlapping `region` (None = all), from the index maps alone (no per-sheet request)."""
        found = []
        for druid in self._index_druids:
            for feature in self._json(INDEX_URL.format(druid=druid), f"index_{druid}.json")["features"]:
                sheet = parse_index_feature(feature)
                if sheet is not None and (region is None or sheet.bounds.intersects(region)):
                    found.append(sheet)
        return found

    def discover(self, region: BBox | None) -> Iterator[StanfordSheetRef]:
        for sheet in self.sheets(region):
            manifest = self._json(sheet.manifest_url, f"manifest_{sheet.record_id}.json")
            canvas: dict[str, Any] = manifest["sequences"][0]["canvases"][0]
            service: str = canvas["images"][0]["resource"]["service"]["@id"]
            year = self._dater.edition_year(sheet.record_id, service, self._width_px)
            if year is None:
                log.info("stanford: skipping %s (%s), no readable date in its margins", sheet.record_id, sheet.label)
                continue
            if year > self._max_edition_year:
                log.debug("stanford: skipping %s, edition %d is past the cutoff", sheet.record_id, year)
                continue
            image_url = f"{service}/full/{self._width_px},/0/default.jpg"
            yield StanfordSheetRef(
                source_ref=f"stanford:{sheet.record_id}",
                source_item_id=f"stanford:{sheet.record_id}",
                page_index=None,
                title=_title(sheet),
                edition_year=year,
                source_url=image_url,
                license_note=_license_note(manifest, sheet),
                georeference=None,
                image_url=image_url,
                catalogue_extent=CatalogueExtent(bounds_lonlat=sheet.bounds.as_tuple(), datum="tokyo"),
            )

    def fetch(self, ref: StanfordSheetRef) -> FetchedImage:
        response = self._fetcher.get(ref.image_url).expect_ok()
        return FetchedImage(response.body, response.content_type)

    def _json(self, url: str, cache_name: str) -> dict[str, Any]:
        path = self._cache_dir / cache_name
        if path.exists():
            cached: dict[str, Any] = json.loads(path.read_text("utf-8"))
            return cached
        body = self._fetcher.get(url).expect_ok().body
        parsed: dict[str, Any] = json.loads(body)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        return parsed


def parse_index_feature(feature: dict[str, Any]) -> StanfordSheet | None:
    """A sheet from an index-map feature; None when the sheet was never scanned (`available` false)."""
    props: dict[str, Any] = feature["properties"]
    if not props.get("available") or not props.get("iiifUrl"):
        return None
    ring: list[list[float]] = feature["geometry"]["coordinates"][0]
    lons, lats = [p[0] for p in ring], [p[1] for p in ring]
    return StanfordSheet(
        record_id=str(props["recid"]),
        label=str(props.get("label") or props.get("Sheet_ID") or props["recid"]),
        series_title=str(props.get("title", "")),
        bounds=BBox(min(lons), min(lats), max(lons), max(lats)),
        manifest_url=str(props["iiifUrl"]),
    )


def _title(sheet: StanfordSheet) -> str:
    """二万五千分一地形圖 京都近傍 + 京都近傍 7 → 二万五千分一地形圖 京都近傍 7."""
    series, _, area = sheet.series_title.partition(" ")
    return f"{series} {sheet.label}" if area and sheet.label.startswith(area) else f"{sheet.series_title} {sheet.label}"


def _license_note(manifest: dict[str, Any], sheet: StanfordSheet) -> str:
    return (
        f"Stanford Libraries, license: {manifest.get('license', 'n/a')}; "
        f"attribution: {manifest.get('attribution', 'n/a')}; item: https://purl.stanford.edu/{sheet.record_id}"
    )
