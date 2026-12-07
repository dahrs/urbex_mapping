"""Test doubles and fixture helpers shared across test files (no network, ever — spec §6)."""

from __future__ import annotations

from pathlib import Path

from urbex_mapping.common.geo import flip_tile_row, lonlat_to_tile
from urbex_mapping.common.http import HttpResponse
from urbex_mapping.retrieval.sites.konjaku import BLOCK_LEVELS, CATALOG_URL, MIN_ZOOM, TILE_ROOT

FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"
KYOTO_LONLAT = (135.7681, 35.0116)


class FakeFetcher:
    """Serves registered responses (exact URL, else longest registered prefix), 404 for anything else."""

    def __init__(self) -> None:
        self._exact: dict[str, HttpResponse] = {}
        self._prefixes: dict[str, HttpResponse] = {}
        self.requested: list[str] = []

    def add(self, url: str, body: bytes, content_type: str = "application/octet-stream", status: int = 200) -> None:
        self._exact[url] = HttpResponse(url, status, content_type, body)

    def add_prefix(self, prefix: str, body: bytes, content_type: str = "application/octet-stream") -> None:
        self._prefixes[prefix] = HttpResponse(prefix, 200, content_type, body)

    def get(self, url: str) -> HttpResponse:
        self.requested.append(url)
        if url in self._exact:
            return self._exact[url]
        matches = [prefix for prefix in self._prefixes if url.startswith(prefix)]
        if matches:
            found = self._prefixes[max(matches, key=len)]
            return HttpResponse(url, found.status, found.content_type, found.body)
        return HttpResponse(url, 404, "text/html", b"<html>404</html>")


def tile_url(dataset: str, era: str, zoom: int, x: int, y: int) -> str:
    """Konjaku URL for XYZ tile (x, y) — the server numbers rows TMS-style."""
    return f"{TILE_ROOT}/{dataset}/{era}/{zoom}/{x}/{flip_tile_row(y, zoom)}.png"


def register_konjaku_catalog(fake: FakeFetcher) -> None:
    fake.add(CATALOG_URL, (FIXTURES / "retrieval" / "konjaku" / "tilemapservice.html").read_bytes(), "text/html")


def register_tile_chain(
    fake: FakeFetcher, dataset: str, era: str, lonlat: tuple[float, float], max_zoom: int = 16
) -> tuple[int, int]:
    """Make tiles exist from MIN_ZOOM down to the block level above `lonlat`; return that block's (x, y)."""
    tile = (FIXTURES / "retrieval" / "konjaku" / "tile_keihansin_00_z16_57484_39578.png").read_bytes()
    block = (0, 0)
    for zoom in range(MIN_ZOOM, max_zoom - BLOCK_LEVELS + 1):
        block = lonlat_to_tile(*lonlat, zoom)
        fake.add(tile_url(dataset, era, zoom, *block), tile, "image/png")
    return block
