"""A minimal Mapbox Vector Tile reader: each feature's layer, tags and one position (spike 11).

Enough for point symbols and labels, read straight off the protobuf (no dependency): the position is a feature's
first vertex, exact for a point, a rough place for a line or an area.
"""

from __future__ import annotations

import math
import struct
from dataclasses import dataclass

TagValue = str | float | int | bool


@dataclass(frozen=True)
class MvtFeature:
    layer: str
    lonlat: tuple[float, float]
    tags: dict[str, TagValue]


def tile_lonlat(z: int, x: float, y: float) -> tuple[float, float]:
    """Web Mercator tile coordinates (fractional) to lon/lat."""
    n = 2**z
    return x / n * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))


def decode(tile: bytes, z: int, x: int, y: int, layers: frozenset[str]) -> list[MvtFeature]:
    """The features of `layers` in tile (z, x, y)."""
    features = []
    for number, layer_buf in _fields(tile):
        if number != 3 or not isinstance(layer_buf, bytes):
            continue
        layer = _fields(layer_buf)
        name = next(_text(v) for n, v in layer if n == 1)
        if name not in layers:
            continue
        keys = [_text(v) for n, v in layer if n == 3]
        values = [_value(v) for n, v in layer if n == 4 and isinstance(v, bytes)]
        extent = next((v for n, v in layer if n == 5 and isinstance(v, int)), 4096)
        for n, feature_buf in layer:
            if n != 2 or not isinstance(feature_buf, bytes):
                continue
            fields = _fields(feature_buf)
            tags = next((_packed(v) for k, v in fields if k == 2 and isinstance(v, bytes)), [])
            geometry = next((_packed(v) for k, v in fields if k == 4 and isinstance(v, bytes)), [])
            if len(geometry) < 3:
                continue
            px, py = _zigzag(geometry[1]), _zigzag(geometry[2])
            lonlat = tile_lonlat(z, x + px / extent, y + py / extent)
            features.append(
                MvtFeature(name, lonlat, {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags) - 1, 2)})
            )
    return features


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        b = buf[i]
        i += 1
        value |= (b & 0x7F) << shift
        if b < 0x80:
            return value, i
        shift += 7


def _fields(buf: bytes) -> list[tuple[int, int | bytes]]:
    """(field number, value): an int for a varint, bytes for anything else."""
    out: list[tuple[int, int | bytes]] = []
    i = 0
    while i < len(buf):
        key, i = _varint(buf, i)
        number, wire = key >> 3, key & 7
        value: int | bytes
        if wire == 0:
            value, i = _varint(buf, i)
        elif wire == 2:
            length, i = _varint(buf, i)
            value, i = buf[i : i + length], i + length
        elif wire == 1:
            value, i = buf[i : i + 8], i + 8
        elif wire == 5:
            value, i = buf[i : i + 4], i + 4
        else:
            raise ValueError(f"unsupported protobuf wire type {wire}")
        out.append((number, value))
    return out


def _packed(buf: bytes) -> list[int]:
    out, i = [], 0
    while i < len(buf):
        value, i = _varint(buf, i)
        out.append(value)
    return out


def _zigzag(n: int) -> int:
    return (n >> 1) ^ -(n & 1)


def _text(value: int | bytes) -> str:
    if not isinstance(value, bytes):
        raise ValueError("expected a string field")
    return value.decode()


def _value(buf: bytes) -> TagValue:
    for number, v in _fields(buf):
        if number == 1 and isinstance(v, bytes):
            return v.decode()
        if number == 2 and isinstance(v, bytes):
            return float(struct.unpack("<f", v)[0])
        if number == 3 and isinstance(v, bytes):
            return float(struct.unpack("<d", v)[0])
        if number in (4, 5) and isinstance(v, int):
            return v
        if number == 6 and isinstance(v, int):
            return _zigzag(v)
        if number == 7 and isinstance(v, int):
            return bool(v)
    raise ValueError("empty vector tile value")
