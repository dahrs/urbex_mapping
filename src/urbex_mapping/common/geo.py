"""Shared geographic helpers: WGS84 bounding boxes and web-map tile math (coordinates per spec §0)."""

from __future__ import annotations

import math
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Literal

from urbex_mapping.contracts.raw_map_asset import CatalogueExtent

# Web Mercator is undefined at the poles; tile math clamps to this latitude.
_MAX_MERCATOR_LAT = 85.05112878


@dataclass(frozen=True)
class BBox:
    """WGS84 lon/lat bounding box."""

    west: float
    south: float
    east: float
    north: float

    def __post_init__(self) -> None:
        if not (-180 <= self.west < self.east <= 180 and -90 <= self.south < self.north <= 90):
            raise ValueError(f"invalid bbox, need west<east and south<north within lon/lat range: {self}")

    @classmethod
    def parse(cls, text: str) -> BBox:
        """Parse "west,south,east,north"."""
        parts = text.split(",")
        if len(parts) != 4:
            raise ValueError(f"bbox must be 'west,south,east,north', got {text!r}")
        west, south, east, north = (float(part) for part in parts)
        return cls(west, south, east, north)

    def intersects(self, other: BBox) -> bool:
        return (
            self.west < other.east and other.west < self.east and self.south < other.north and other.south < self.north
        )

    def as_tuple(self) -> tuple[float, float, float, float]:
        return (self.west, self.south, self.east, self.north)


def tokyo_to_wgs84(lon: float, lat: float) -> tuple[float, float]:
    """Tokyo datum → WGS84 in Japan, by the standard approximate formulas (a few metres; the shift is ~400 m)."""
    return (
        lon - 0.000046038 * lat - 0.000083043 * lon + 0.01004,
        lat - 0.00010695 * lat + 0.000017464 * lon + 0.0046017,
    )


Corner = Literal["tl", "tr", "bl", "br"]
CORNERS: tuple[Corner, ...] = ("tl", "tr", "bl", "br")


def frame_corners_wgs84(extent: CatalogueExtent) -> dict[Corner, tuple[float, float]]:
    """A catalogue frame's corners in WGS84 (lon, lat)."""
    west, south, east, north = extent.bounds_lonlat
    corners: dict[Corner, tuple[float, float]] = {
        "tl": (west, north),
        "tr": (east, north),
        "bl": (west, south),
        "br": (east, south),
    }
    if extent.datum == "tokyo":
        return {k: tokyo_to_wgs84(*v) for k, v in corners.items()}
    return corners


def lonlat_to_tile(lon: float, lat: float, zoom: int) -> tuple[int, int]:
    """Web-map tile (x, y) containing a point; y counts from the north (XYZ numbering)."""
    n = 1 << zoom
    lat = max(-_MAX_MERCATOR_LAT, min(_MAX_MERCATOR_LAT, lat))
    x = int((lon + 180.0) / 360.0 * n)
    y = int((1.0 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2.0 * n)
    return min(max(x, 0), n - 1), min(max(y, 0), n - 1)


def tile_bounds(x: int, y: int, zoom: int) -> BBox:
    """Lon/lat bounds of XYZ tile (x, y)."""
    n = 1 << zoom

    def lat_of_row_edge(row: int) -> float:
        return math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * row / n))))

    return BBox(
        west=x / n * 360.0 - 180.0,
        south=lat_of_row_edge(y + 1),
        east=(x + 1) / n * 360.0 - 180.0,
        north=lat_of_row_edge(y),
    )


def tiles_covering(bbox: BBox, zoom: int) -> Iterator[tuple[int, int]]:
    """Every XYZ tile at `zoom` that overlaps `bbox`."""
    x_min, y_min = lonlat_to_tile(bbox.west, bbox.north, zoom)
    x_max, y_max = lonlat_to_tile(bbox.east, bbox.south, zoom)
    for x in range(x_min, x_max + 1):
        for y in range(y_min, y_max + 1):
            yield x, y


def flip_tile_row(y: int, zoom: int) -> int:
    """Convert a tile row between XYZ (origin north) and TMS (origin south) numbering; it's its own inverse."""
    return (1 << zoom) - 1 - y
