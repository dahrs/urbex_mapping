"""Spike 11: fetch GSI's vector tiles (experimental_bvmap, z16) and annotations (experimental_anno, z15) over one
sheet's footprint and decode them to plain point lists (`data/processed/spike11/<sheet>/`).

Usage: uv run python spikes/11_gsi/fetch.py <diff json of the sheet>
"""

from __future__ import annotations

import json
import math
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

BASE = "https://cyberjapandata.gsi.go.jp/xyz"
USER_AGENT = "urbex-mapping-research/0.1"
PAUSE_S = 0.2


def tile_of(lon: float, lat: float, z: int) -> tuple[int, int]:
    n = 2**z
    return int((lon + 180) / 360 * n), int((1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n)


def lonlat_of(z: int, x: float, y: float) -> tuple[float, float]:
    n = 2**z
    return x / n * 360 - 180, math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))


def get(url: str, cache: Path) -> bytes | None:
    if cache.exists():
        return cache.read_bytes() or None
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            body: bytes = response.read()
    except urllib.error.HTTPError as error:
        if error.code != 404:
            raise
        body = b""  # no data there
    cache.parent.mkdir(parents=True, exist_ok=True)
    cache.write_bytes(body)
    time.sleep(PAUSE_S)
    return body or None


# --- a minimal Mapbox Vector Tile decoder (protobuf by hand: layers, features, point geometry) ---


def _varint(buf: bytes, i: int) -> tuple[int, int]:
    shift = value = 0
    while True:
        b = buf[i]
        i += 1
        value |= (b & 0x7F) << shift
        if b < 0x80:
            return value, i
        shift += 7


def _fields(buf: bytes) -> list[tuple[int, int, Any]]:
    out, i = [], 0
    while i < len(buf):
        key, i = _varint(buf, i)
        number, wire = key >> 3, key & 7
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
            raise ValueError(f"wire type {wire}")
        out.append((number, wire, value))
    return out


def _packed(buf: bytes) -> list[int]:
    out, i = [], 0
    while i < len(buf):
        v, i = _varint(buf, i)
        out.append(v)
    return out


def _value(buf: bytes) -> Any:
    import struct

    for number, _, v in _fields(buf):
        if number == 1:
            return v.decode()
        if number == 2:
            return struct.unpack("<f", v)[0]
        if number == 3:
            return struct.unpack("<d", v)[0]
        if number in (4, 5):
            return v
        if number == 6:
            return (v >> 1) ^ -(v & 1)
        if number == 7:
            return bool(v)
    return None


def _first_point(geometry: list[int]) -> tuple[int, int]:
    """The first vertex: enough for a symbol (a point) and a rough position for a line or area."""
    dx, dy = geometry[1], geometry[2]
    return (dx >> 1) ^ -(dx & 1), (dy >> 1) ^ -(dy & 1)


def decode(tile: bytes, z: int, x: int, y: int, wanted: set[str]) -> list[dict[str, Any]]:
    features = []
    for number, _, layer_buf in _fields(tile):
        if number != 3:
            continue
        layer = _fields(layer_buf)
        name = next(v.decode() for n, _, v in layer if n == 1)
        if name not in wanted:
            continue
        keys = [v.decode() for n, _, v in layer if n == 3]
        values = [_value(v) for n, _, v in layer if n == 4]
        extent = next((v for n, _, v in layer if n == 5), 4096)
        for n, _, feature_buf in layer:
            if n != 2:
                continue
            fields = _fields(feature_buf)
            tags = next((_packed(v) for k, _, v in fields if k == 2), [])
            geometry = next((_packed(v) for k, _, v in fields if k == 4), [])
            gtype = next((v for k, _, v in fields if k == 3), 0)
            if len(geometry) < 3:
                continue
            px, py = _first_point(geometry)
            lon, lat = lonlat_of(z, x + px / extent, y + py / extent)
            props = {keys[tags[i]]: values[tags[i + 1]] for i in range(0, len(tags), 2)}
            features.append({"layer": name, "type": gtype, "lonlat": [round(lon, 7), round(lat, 7)], **props})
    return features


def main() -> None:
    diff = json.loads(Path(sys.argv[1]).read_text("utf-8"))
    ring = diff["footprint_lonlat"]
    pad = 0.005
    west, east = min(p[0] for p in ring) - pad, max(p[0] for p in ring) + pad
    south, north = min(p[1] for p in ring) - pad, max(p[1] for p in ring) + pad
    root = Path("data/processed/spike11") / diff["source_ref"].replace(":", "_")
    for name, z, path, fmt in (
        ("bvmap", 16, "experimental_bvmap", "pbf"),
        ("anno", 15, "experimental_anno", "geojson"),
    ):
        (x0, y0), (x1, y1) = tile_of(west, north, z), tile_of(east, south, z)
        out = []
        for x in range(x0, x1 + 1):
            for y in range(y0, y1 + 1):
                body = get(f"{BASE}/{path}/{z}/{x}/{y}.{fmt}", root / "tiles" / name / f"{z}_{x}_{y}.{fmt}")
                if body is None:
                    continue
                if fmt == "pbf":
                    out += decode(body, z, x, y, {"symbol", "label", "building"})
                else:
                    for f in json.loads(body)["features"]:
                        lon, lat = f["geometry"]["coordinates"][:2]
                        out.append({"layer": "anno", "lonlat": [lon, lat], **f["properties"]})
        (root / f"{name}.json").write_text(json.dumps(out, ensure_ascii=False), "utf-8")
        print(name, (x1 - x0 + 1) * (y1 - y0 + 1), "tiles,", len(out), "features")


if __name__ == "__main__":
    main()
