"""今昔マップ on the web (ktgis.net): army survey maps for regions across Japan, as pre-aligned web-map tiles.

The tile service is offered for external use (ROADMAP §6.1) on condition that 「今昔マップ on the web」 is
shown wherever the imagery is displayed. Tiles use TMS numbering (row 0 = south). Coverage is found
top-down: a tile only exists where the map does, so only children of existing tiles are probed.
Each asset is a block of 16x16 max-zoom tiles mosaicked into one image, with its bounds recorded
as a source georeference (spec §1).
"""

from __future__ import annotations

import io
import logging
import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from html.parser import HTMLParser
from pathlib import Path
from typing import ClassVar

from PIL import Image

from urbex_mapping.common.geo import BBox, flip_tile_row, tile_bounds, tiles_covering
from urbex_mapping.common.http import Fetcher
from urbex_mapping.contracts.raw_map_asset import SourceGeoreference
from urbex_mapping.retrieval.base import MapSource
from urbex_mapping.retrieval.models import AssetRef, FetchedImage

log = logging.getLogger(__name__)

CATALOG_URL = "https://ktgis.net/kjmapw/tilemapservice.html"
TILE_ROOT = "https://ktgis.net/kjmapw/kjtilemap"
MIN_ZOOM = 8
DEFAULT_MAX_ZOOM = 16
# The catalog page states these two datasets only go up to z15.
_MAX_ZOOM_OVERRIDES = {"tohoku_pacific_coast": 15, "kanto": 15}
BLOCK_LEVELS = 4
BLOCK_TILES = 2**BLOCK_LEVELS
TILE_PX = 256
JAPAN_BBOX = BBox(west=122.9, south=24.0, east=146.0, north=45.6)
LICENSE_NOTE = (
    "Tiles from 今昔マップ on the web (谷謙二, Saitama Univ.) of 大日本帝國陸地測量部 survey maps. "
    "Condition: show 「今昔マップ on the web」 wherever displayed; contact the author before any public release "
    f"({CATALOG_URL})."
)
_CATALOG_HEADER = ["データセット", "データセットフォルダ", "時期", "時期フォルダ"]
_YEAR_RE = re.compile(r"\d{4}")


@dataclass(frozen=True)
class KonjakuEra:
    """One dataset (region) at one period: a tile layer."""

    dataset_name: str
    dataset: str
    era_label: str
    era: str
    year_start: int
    year_end: int

    @property
    def max_zoom(self) -> int:
        return _MAX_ZOOM_OVERRIDES.get(self.dataset, DEFAULT_MAX_ZOOM)


@dataclass(frozen=True)
class KonjakuBlockRef(AssetRef):
    dataset: str
    era: str
    zoom: int
    block_x: int
    block_y: int
    """Block coordinates are the XYZ tile coordinates at `zoom - BLOCK_LEVELS`."""


class KonjakuSource(MapSource[KonjakuBlockRef]):
    name: ClassVar[str] = "konjaku"
    version: ClassVar[str] = "1"

    def __init__(
        self, fetcher: Fetcher, tile_cache_dir: Path, *, max_edition_year: int, datasets: set[str] | None = None
    ) -> None:
        self._fetcher = fetcher
        self._tiles = TileCache(fetcher, tile_cache_dir)
        self._max_edition_year = max_edition_year
        self._datasets = datasets

    def eras(self) -> list[KonjakuEra]:
        """Tile layers within the edition cutoff (and the dataset filter, if any)."""
        catalog = parse_catalog(self._fetcher.get(CATALOG_URL).expect_ok().body.decode("utf-8"))
        if self._datasets is not None:
            unknown = self._datasets - {era.dataset for era in catalog}
            if unknown:
                raise ValueError(f"unknown konjaku dataset(s): {sorted(unknown)}")
        return [
            era
            for era in catalog
            if era.year_end <= self._max_edition_year and (self._datasets is None or era.dataset in self._datasets)
        ]

    def discover(self, region: BBox | None) -> Iterator[KonjakuBlockRef]:
        area = region or JAPAN_BBOX
        for era in self.eras():
            blocks = 0
            for ref in self._blocks(era, area):
                blocks += 1
                yield ref
            log.info("konjaku: %s/%s (%s) has %d block(s) in area", era.dataset, era.era, era.era_label, blocks)

    def fetch(self, ref: KonjakuBlockRef) -> FetchedImage | None:
        x0, y0 = ref.block_x * BLOCK_TILES, ref.block_y * BLOCK_TILES
        mosaic = Image.new("RGB", (BLOCK_TILES * TILE_PX, BLOCK_TILES * TILE_PX), "white")
        found = 0
        for dy in range(BLOCK_TILES):
            for dx in range(BLOCK_TILES):
                tile = self._tiles.get(ref.dataset, ref.era, ref.zoom, x0 + dx, y0 + dy)
                if tile is None:
                    continue
                with Image.open(io.BytesIO(tile)) as decoded:
                    # Paste through the alpha channel so transparent no-data areas stay white.
                    rgba = decoded.convert("RGBA")
                mosaic.paste(rgba, (dx * TILE_PX, dy * TILE_PX), rgba)
                found += 1
        if found == 0:
            return None
        out = io.BytesIO()
        mosaic.save(out, format="PNG")
        return FetchedImage(out.getvalue(), "image/png")

    def _blocks(self, era: KonjakuEra, area: BBox) -> Iterator[KonjakuBlockRef]:
        block_zoom = era.max_zoom - BLOCK_LEVELS
        frontier = [tile for tile in tiles_covering(area, MIN_ZOOM) if self._exists(era, MIN_ZOOM, *tile)]
        for zoom in range(MIN_ZOOM + 1, block_zoom + 1):
            frontier = [
                child
                for x, y in frontier
                for child in ((2 * x, 2 * y), (2 * x + 1, 2 * y), (2 * x, 2 * y + 1), (2 * x + 1, 2 * y + 1))
                if tile_bounds(*child, zoom).intersects(area) and self._exists(era, zoom, *child)
            ]
        for block_x, block_y in frontier:
            yield KonjakuBlockRef(
                source_ref=f"konjaku:{era.dataset}:{era.era}:{era.max_zoom}:{block_x}:{block_y}",
                source_item_id=f"konjaku:{era.dataset}:{era.era}",
                page_index=None,
                title=f"{era.dataset_name} {era.era_label}",
                edition_year=era.year_end,
                source_url=f"{TILE_ROOT}/{era.dataset}/{era.era}/{era.max_zoom}/",
                license_note=LICENSE_NOTE,
                georeference=SourceGeoreference(
                    crs="EPSG:3857", bounds_lonlat=tile_bounds(block_x, block_y, block_zoom).as_tuple()
                ),
                dataset=era.dataset,
                era=era.era,
                zoom=era.max_zoom,
                block_x=block_x,
                block_y=block_y,
            )

    def _exists(self, era: KonjakuEra, zoom: int, x: int, y: int) -> bool:
        return self._tiles.get(era.dataset, era.era, zoom, x, y) is not None


class TileCache:
    """Tiles as downloaded, on disk, including remembered 404s — no tile is ever requested twice."""

    def __init__(self, fetcher: Fetcher, cache_dir: Path) -> None:
        self._fetcher = fetcher
        self._cache_dir = cache_dir

    def get(self, dataset: str, era: str, zoom: int, x: int, y: int) -> bytes | None:
        """Tile at XYZ (x, y), or None if the source has no tile there."""
        tms_y = flip_tile_row(y, zoom)
        path = self._cache_dir / dataset / era / str(zoom) / str(x) / f"{tms_y}.png"
        missing_marker = path.with_suffix(".404")
        if path.exists():
            return path.read_bytes()
        if missing_marker.exists():
            return None
        response = self._fetcher.get(f"{TILE_ROOT}/{dataset}/{era}/{zoom}/{x}/{tms_y}.png")
        path.parent.mkdir(parents=True, exist_ok=True)
        if response.status == 404:
            missing_marker.touch()
            return None
        body = response.expect_ok().body
        partial = path.with_name(path.name + ".partial")
        partial.write_bytes(body)
        os.replace(partial, path)
        return body


def parse_catalog(html: str) -> list[KonjakuEra]:
    """Parse the dataset/era table on the tile-service page into tile layers."""
    parser = _TableRowParser()
    parser.feed(html)
    parser.close()
    rows = parser.rows
    try:
        start = rows.index(_CATALOG_HEADER) + 1
    except ValueError:
        raise ValueError("konjaku catalog page no longer has the expected dataset table") from None

    eras: list[KonjakuEra] = []
    dataset_name = dataset = ""
    for cells in rows[start:]:
        if len(cells) == 4:
            dataset_name, dataset, era_label, era = cells
        elif len(cells) == 2 and dataset:
            era_label, era = cells
        else:
            break
        years = [int(year) for year in _YEAR_RE.findall(era_label)]
        if not years:
            raise ValueError(f"konjaku catalog: no year in era label {era_label!r} ({dataset})")
        eras.append(KonjakuEra(dataset_name, dataset, era_label, era, years[0], years[-1]))
    return eras


class _TableRowParser(HTMLParser):
    """Collects table rows as lists of cell texts. A new <td> closes the previous one, because the
    catalog page has cells with a missing </td>."""

    def __init__(self) -> None:
        super().__init__()
        self.rows: list[list[str]] = []
        self._cell: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag == "tr":
            self._finish_cell()
            self.rows.append([])
        elif tag == "td":
            self._finish_cell()
            self._cell = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("td", "tr"):
            self._finish_cell()

    def handle_data(self, data: str) -> None:
        if self._cell is not None:
            self._cell.append(data)

    def _finish_cell(self) -> None:
        if self._cell is not None and self.rows:
            self.rows[-1].append("".join(self._cell).strip())
        self._cell = None
