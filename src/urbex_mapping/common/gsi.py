"""Today's map by GSI (国土地理院), as a second modern source beside OSM (spike 11).

GSI's national map is drawn by the army survey's successor with the same symbol set, and covers the countryside
OSM's volunteers have not reached: on rural 京都近傍 14, 22 of 29 "missing" temples and shrines where OSM is sparse
had a GSI symbol of their kind there. Read from the experimental vector tiles (`experimental_bvmap`, z16): each map
symbol of a kind stage 4 compares (`SYMBOL_KINDS`), and each temple/shrine name (`NAME_KINDS`). A symbol has no
name, so it can only match by kind; a name can match by name.

Tiles are cached under `cache_dir` (a 404 — no data there — as an empty file), so a sheet is fetched once. Free to
use with attribution (`ATTRIBUTION`). Features come as `OsmFeature`s with refs `gsi:<layer>/<z>/<x>/<y>/<n>`, so
stage 4 compares them like OSM's.
"""

from __future__ import annotations

import logging
from pathlib import Path

from urbex_mapping.common.geo import BBox, tiles_covering
from urbex_mapping.common.http import Fetcher
from urbex_mapping.common.mvt import decode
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
# `annoCtg` of names in the `label` layer.
NAME_KINDS: dict[int, OsmKind] = {661: "shrine", 662: "temple"}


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
        for n, f in enumerate(decode(body, ZOOM, x, y, frozenset({"symbol", "label"}))):
            code = f.tags.get("ftCode") if f.layer == "symbol" else f.tags.get("annoCtg")
            kind = (SYMBOL_KINDS if f.layer == "symbol" else NAME_KINDS).get(code) if isinstance(code, int) else None
            name = f.tags.get("knj")
            if kind is None or (f.layer == "label" and not isinstance(name, str)):
                continue
            lon, lat = round(f.lonlat[0], 7), round(f.lonlat[1], 7)
            features.append(
                OsmFeature(
                    ref=f"gsi:{f.layer}/{ZOOM}/{x}/{y}/{n}",
                    name=name if isinstance(name, str) else None,
                    kinds=(kind,),
                    lonlat=(lon, lat),
                    bounds=(lon, lat, lon, lat),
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


def _inside(lonlat: tuple[float, float], bbox: BBox) -> bool:
    return bbox.west <= lonlat[0] <= bbox.east and bbox.south <= lonlat[1] <= bbox.north
