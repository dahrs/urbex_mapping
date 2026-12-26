"""Test doubles and fixture helpers shared across test files (no network, ever — spec §6)."""

from __future__ import annotations

import hashlib
import io
import json
import math
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path

from PIL import Image
from pydantic import BaseModel, ConfigDict

from urbex_mapping.common.claude_cli import ClaudeReply
from urbex_mapping.common.geo import BBox, flip_tile_row, lonlat_to_tile
from urbex_mapping.common.http import HttpResponse
from urbex_mapping.common.osm import OsmFeature
from urbex_mapping.contracts.map_annotation import ICON_GROUPS, IconGroup, MapAnnotation, POICandidate
from urbex_mapping.contracts.raw_map_asset import MANIFEST_NAME, RawMapAsset
from urbex_mapping.retrieval.sites.konjaku import BLOCK_LEVELS, CATALOG_URL, MIN_ZOOM, TILE_ROOT

FIXTURES = Path(__file__).resolve().parent.parent / "data" / "fixtures"
KYOTO_LONLAT = (135.7681, 35.0116)
GROUND_TRUTH_TOLERANCE_PX = 40


def store_raw_asset(
    raw_dir: Path,
    image: Image.Image,
    *,
    source_ref: str,
    page_index: int | None = None,
    title: str = "test map",
    edition_year: int = 1928,
) -> RawMapAsset:
    """Write `image` as PNG under `raw_dir` and return the RawMapAsset describing it (no manifest)."""
    buffer = io.BytesIO()
    image.save(buffer, "PNG")
    content_hash = hashlib.sha256(buffer.getvalue()).hexdigest()
    local_path = Path("images") / f"{content_hash}.png"
    (raw_dir / local_path).parent.mkdir(parents=True, exist_ok=True)
    (raw_dir / local_path).write_bytes(buffer.getvalue())
    return RawMapAsset(
        source="test",
        source_ref=source_ref,
        source_item_id="test:item",
        page_index=page_index,
        title=title,
        edition_year=edition_year,
        source_url="https://example.org/map",
        license_note="test fixture",
        georeference=None,
        local_path=local_path,
        content_hash=content_hash,
        mime_type="image/png",
        width=image.width,
        height=image.height,
        retrieved_at=datetime(2026, 12, 7, tzinfo=UTC),
        stage_version="retrieval/test@1",
    )


# Catalogue data for the stage-2 image fixtures, as the system prompt sees it. All three stand for
# NDL's 1928 sheet: the × maps place an old-style label (old form 黑) in Fushimi, on that sheet's area.
# Tagged as a modern GSI sheet instead, opus "modernised" 黑 to 黒 in 4 of 6 reads (spike 02, run g).
UNDERSTANDING_FIXTURE_SHEETS: dict[str, tuple[str, int]] = {
    "ndl_1118645_6_momoyama_1024.jpg": ("京都近郊 東南部", 1928),
    "synthetic_cross_terrain_only.jpg": ("京都近郊 東南部", 1928),
    "synthetic_cross_on_map.jpg": ("京都近郊 東南部", 1928),
}


def store_understanding_fixture(raw_dir: Path, image_file: str, *, source_ref: str) -> RawMapAsset:
    """Store one of `data/fixtures/understanding/`'s images with its sheet's catalogue data."""
    title, edition_year = UNDERSTANDING_FIXTURE_SHEETS[image_file]
    image = Image.open(FIXTURES / "understanding" / image_file)
    return store_raw_asset(raw_dir, image, source_ref=source_ref, title=title, edition_year=edition_year)


class FakeLlm:
    """Answers with `respond(prompt, images)`; records every call."""

    def __init__(self, respond: Callable[[str, Sequence[bytes]], str], model: str = "fake-model") -> None:
        self._respond = respond
        self._model = model
        self.calls: list[str] = []
        self.systems: list[str | None] = []

    @property
    def model(self) -> str:
        return self._model

    def ask(self, text: str, images: Sequence[bytes] = (), *, system: str | None = None) -> ClaudeReply:
        self.calls.append(text)
        self.systems.append(system)
        reply = self._respond(text, images)
        return ClaudeReply(text=reply, model=self._model, input_tokens=1, output_tokens=1, duration_ms=1)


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


class TruthPlace(BaseModel):
    """One hand-labelled place: printed label, equally valid readings, kind, and where a right answer may point."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    label: str
    accept: list[str]
    group: IconGroup
    anchors: list[tuple[int, int]]

    def reads(self, poi: POICandidate | None) -> bool:
        return poi is not None and poi.label_text in {self.label, *self.accept}


def load_ground_truth(name: str) -> list[TruthPlace]:
    """Hand-labelled places for a stage-2 fixture image (`data/fixtures/understanding/ground_truth_<name>.json`)."""
    raw = json.loads((FIXTURES / "understanding" / f"ground_truth_{name}.json").read_text(encoding="utf-8"))
    return [TruthPlace.model_validate(place) for place in raw["places"]]


def match_ground_truth(
    annotation: MapAnnotation, places: list[TruthPlace], tolerance_px: float = GROUND_TRUTH_TOLERANCE_PX
) -> dict[str, POICandidate | None]:
    """Truth label -> nearest POI that *locates* it: right kind or right label, within tolerance of an anchor."""
    found: dict[str, POICandidate | None] = {}
    for place in places:
        near = [
            (min(math.dist(p.pixel_xy, a) for a in place.anchors), p)
            for p in annotation.pois
            if ICON_GROUPS[p.icon_class] == place.group or place.reads(p)
        ]
        hits = [(d, p) for d, p in near if d <= tolerance_px]
        found[place.label] = min(hits, key=lambda n: n[0])[1] if hits else None
    return found


# ---- stage 3: a synthetic sheet whose true pixel → lon/lat transform is known

SHEET_LON0, SHEET_LAT0 = 135.75, 35.0
SHEET_DEG_PER_PX = (2.2e-5, 1.8e-5)  # ~2 m/px each way at this latitude


def sheet_lonlat(px: float, py: float) -> tuple[float, float]:
    """The synthetic sheet's true position of a pixel (north up)."""
    return SHEET_LON0 + px * SHEET_DEG_PER_PX[0], SHEET_LAT0 - py * SHEET_DEG_PER_PX[1]


def georef_poi(
    n: int,
    label: str | None,
    xy: tuple[int, int],
    *,
    status: str = "auto_accepted",
    icon_class: str = "temple",
) -> POICandidate:
    return POICandidate.model_validate(
        {
            "poi_id": f"s-{n}",
            "pixel_xy": xy,
            "label_text": label,
            "label_translation": None,
            "known_as": None,
            "icon_class": icon_class,
            "description": None,
            "symbol": None,
            "confidence": 1.0 if status == "auto_accepted" else 0.5,
            "review_status": status,
        }
    )


def osm_feature(
    ref: int, name: str | None, lonlat: tuple[float, float], kinds: tuple[str, ...] = ("temple",)
) -> OsmFeature:
    lon, lat = lonlat
    return OsmFeature.model_validate(
        {"ref": f"osm:node/{ref}", "name": name, "kinds": kinds, "lonlat": (lon, lat), "bounds": (lon, lat, lon, lat)}
    )


ANCHOR_NAMES = ("東福寺", "清水寺", "高臺寺", "泉涌寺", "勸修寺", "隨心院", "三寶院", "藤森神社", "宇治陵", "音羽山")


def synthetic_sheet() -> tuple[list[POICandidate], list[OsmFeature]]:
    """10 named places with OSM features 30–80 m from their label, a name repeated 3 times in OSM (never a seed),
    two misreads whose namesakes lie km away, places in review, and an unlabelled symbol."""
    pois, features = [], []
    for n, name in enumerate(ANCHOR_NAMES):
        xy = (400 + (n % 5) * 900, 400 + (n // 5) * 1800)
        pois.append(georef_poi(n, name, xy))
        lon, lat = sheet_lonlat(*xy)
        wobble = 0.0004 * ((-1) ** n)  # ~30–40 m
        features.append(
            osm_feature(
                n, name.replace("勸", "勧").replace("寶", "宝").replace("隨", "随"), (lon + wobble, lat - wobble)
            )
        )
    pois.append(georef_poi(20, "八幡神社", (2000, 1200), icon_class="shrine"))
    for k, xy in enumerate(((2000, 1200), (100, 2500), (4000, 100))):
        features.append(osm_feature(20 + k, "八幡神社", sheet_lonlat(*xy), ("shrine",)))
    pois.append(georef_poi(30, "仁明天皇陵", (1500, 1500), icon_class="tomb"))  # its namesake is 20 km away
    features.append(osm_feature(30, "仁明天皇陵", (135.95, 34.85), ("tomb",)))
    pois.append(georef_poi(31, "伏見城", (3000, 900), icon_class="castle_site"))  # misplaced by 2 km
    features.append(
        osm_feature(31, "伏見城", (sheet_lonlat(3000, 900)[0] + 0.02, sheet_lonlat(3000, 900)[1]), ("historic",))
    )
    pois.append(georef_poi(40, "毘沙門堂", (900, 900), status="needs_review"))
    features.append(osm_feature(40, "毘沙門堂", sheet_lonlat(900, 900)))
    pois.append(georef_poi(41, None, (2500, 2500)))
    return pois, features


class FakeGazetteer:
    def __init__(self, features: list[OsmFeature]) -> None:
        self._features = features
        self.calls: list[BBox] = []

    @property
    def source_version(self) -> str:
        return "fake"

    def features(self, bbox: BBox) -> list[OsmFeature]:
        self.calls.append(bbox)
        return self._features


def store_annotated(data_dir: Path) -> str:
    """The synthetic sheet stored (manifest) and annotated under `data_dir`, as stages 1–2 leave it; its hash."""
    raw = data_dir / "raw"
    asset = store_raw_asset(raw, Image.new("L", (50, 40)), source_ref="test:sheet")
    (raw / MANIFEST_NAME).write_text(asset.model_dump_json() + "\n", encoding="utf-8")
    pois, _ = synthetic_sheet()
    annotation = MapAnnotation(
        source_ref=asset.source_ref,
        asset_content_hash=asset.content_hash,
        page_kind="map",
        legend=[],
        pois=pois,
        annotated_at=datetime(2026, 12, 17, tzinfo=UTC),
        stage_version="understanding@test",
    )
    out = data_dir / "processed" / "understanding"
    out.mkdir(parents=True)
    (out / f"{asset.content_hash}.json").write_text(annotation.model_dump_json(), "utf-8")
    return asset.content_hash


def _pb_varint(n: int) -> bytes:
    out = bytearray()
    while True:
        b = n & 0x7F
        n >>= 7
        out.append(b | (0x80 if n else 0))
        if not n:
            return bytes(out)


def _pb_field(number: int, payload: bytes | int) -> bytes:
    if isinstance(payload, int):
        return _pb_varint(number << 3) + _pb_varint(payload)
    return _pb_varint(number << 3 | 2) + _pb_varint(len(payload)) + payload


def mvt_tile(layers: dict[str, list[tuple[tuple[int, int], dict[str, str | int]]]], extent: int = 4096) -> bytes:
    """A Mapbox Vector Tile: per layer, point features at tile pixel (x, y) with string or uint tags."""
    tile = b""
    for name, features in layers.items():
        keys: list[str] = []
        values: list[str | int] = []
        body = _pb_field(15, 2) + _pb_field(1, name.encode())
        for (x, y), tags in features:
            packed = b""
            for key, value in tags.items():
                keys += [key] if key not in keys else []
                values += [value] if value not in values else []
                packed += _pb_varint(keys.index(key)) + _pb_varint(values.index(value))
            geometry = b"".join(_pb_varint(v) for v in (9, (x << 1) ^ (x >> 31), (y << 1) ^ (y >> 31)))
            body += _pb_field(2, _pb_field(2, packed) + _pb_field(3, 1) + _pb_field(4, geometry))
        body += b"".join(_pb_field(3, k.encode()) for k in keys)
        body += b"".join(
            _pb_field(4, _pb_field(1, v.encode()) if isinstance(v, str) else _pb_field(5, v)) for v in values
        )
        body += _pb_field(5, extent)
        tile += _pb_field(3, body)
    return tile
