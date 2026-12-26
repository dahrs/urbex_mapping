"""Today's map by GSI (国土地理院), as a second modern source beside OSM (spike 11).

GSI's national map is drawn by the army survey's successor with the same symbol set, and covers the countryside
OSM's volunteers have not reached: on rural 京都近傍 14, 22 of 29 "missing" temples and shrines where OSM is sparse
had a GSI symbol of their kind there. Read from the experimental vector tiles (`experimental_bvmap`, z16): each map
symbol of a kind stage 4 compares (`SYMBOL_KINDS`), each temple, shrine, mountain and pass name (`NAME_KINDS`), and
each surveyed height (`HEIGHT_CODES`: triangulation points, benchmarks, spot heights) as a `survey_point`. A symbol
has no name, so it can only match by kind; a name can match by name; a survey point only by its height.

Tiles are cached under `cache_dir` (a 404 — no data there — as an empty file), so a sheet is fetched once. Free to
use with attribution (`ATTRIBUTION`). Features come as `OsmFeature`s with refs `gsi:<layer>/<z>/<x>/<y>/<n>`, so
stage 4 compares them like OSM's.
"""

from __future__ import annotations

import logging
from pathlib import Path

from urbex_mapping.common.geo import BBox, tiles_covering
from urbex_mapping.common.http import Fetcher
from urbex_mapping.common.mvt import MvtFeature, decode
from urbex_mapping.common.osm import OsmFeature, OsmKind

log = logging.getLogger(__name__)

TILE_URL = "https://cyberjapandata.gsi.go.jp/xyz/experimental_bvmap/{z}/{x}/{y}.pbf"
ZOOM = 16
ATTRIBUTION = "出典：国土地理院ベクトルタイル提供実験"
# Symbol `ftCode`s, each checked against OSM features and GSI's own names next to it on 京都近傍 14 (spike 11).
# Left out: old people's homes (3215), fire stations (3242), towers and chimneys (41xx), land use (63xx).
SYMBOL_KINDS: dict[int, OsmKind] = {
    3201: "government",  # 官公署
    3202: "government",  # 裁判所
    3205: "government",  # 市役所
    3211: "police",  # 交番
    3212: "school",  # 高等学校
    3213: "school",  # 中学校
    3214: "school",  # 小学校
    3218: "post_office",
    3231: "shrine",
    3232: "temple",
    3241: "police",  # 警察署
    3243: "hospital",
}
# `annoCtg` of names in the `label` layer. 810 and 832 repeat 312's and 332's names without kana: left out.
NAME_KINDS: dict[int, OsmKind] = {312: "peak", 332: "peak", 661: "shrine", 662: "temple"}  # 332: passes, rocks
# `ftCode`s of points with a surveyed height (`alti`): triangulation points (三角点) and benchmarks (水準点) in the
# `symbol` layer, spot heights (標高点) in `elevation`. Left out: GNSS stations (7101), modern masts.
HEIGHT_CODES = frozenset({7102, 7103, 7201})


class GsiGazetteer:
    def __init__(self, fetcher: Fetcher, cache_dir: Path) -> None:
        self._fetcher = fetcher
        self._cache_dir = cache_dir

    @property
    def source_version(self) -> str:
        return f"gsi-bvmap-z{ZOOM}"

    def features(self, bbox: BBox) -> list[OsmFeature]:
        features = []
        for x, y in tiles_covering(bbox, ZOOM):
            features += [f for f in self._tile_features(x, y) if _inside(f.lonlat, bbox)]
        log.info("gsi: %d features in %s", len(features), bbox.as_tuple())
        return features

    def _tile_features(self, x: int, y: int) -> list[OsmFeature]:
        body = self._tile(x, y)
        if not body:
            return []
        features = []
        for n, f in enumerate(decode(body, ZOOM, x, y, frozenset({"symbol", "label", "elevation"}))):
            kind, name, height = _kind_name_height(f)
            if kind is None:
                continue
            lon, lat = round(f.lonlat[0], 7), round(f.lonlat[1], 7)
            features.append(
                OsmFeature(
                    ref=f"gsi:{f.layer}/{ZOOM}/{x}/{y}/{n}",
                    name=name,
                    kinds=(kind,),
                    lonlat=(lon, lat),
                    bounds=(lon, lat, lon, lat),
                    height_m=height,
                )
            )
        return features

    def _tile(self, x: int, y: int) -> bytes:
        path = self._cache_dir / str(ZOOM) / str(x) / f"{y}.pbf"
        if path.exists():
            return path.read_bytes()
        response = self._fetcher.get(TILE_URL.format(z=ZOOM, x=x, y=y))
        body = b"" if response.status == 404 else response.expect_ok().body
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(body)
        return body


def _kind_name_height(f: MvtFeature) -> tuple[OsmKind | None, str | None, float | None]:
    """What stage 4 compares a tile feature as: its kind (None: not compared), name and surveyed height."""
    code = f.tags.get("annoCtg" if f.layer == "label" else "ftCode")
    if not isinstance(code, int):
        return None, None, None
    if code in HEIGHT_CODES and f.layer in ("symbol", "elevation"):
        height = f.tags.get("alti")
        return ("survey_point", None, float(height)) if isinstance(height, int | float) else (None, None, None)
    if f.layer == "label":
        name = f.tags.get("knj")
        return (NAME_KINDS.get(code), name, None) if isinstance(name, str) else (None, None, None)
    return (SYMBOL_KINDS.get(code), None, None) if f.layer == "symbol" else (None, None, None)


def _inside(lonlat: tuple[float, float], bbox: BBox) -> bool:
    return bbox.west <= lonlat[0] <= bbox.east and bbox.south <= lonlat[1] <= bbox.north
