"""Spike 04: how does stage 2 hold up as the scan gets worse? (uses quota; replies cached, resumable)

A sharp 1:25,000 sheet (Stanford xk687yp0207, 京都東南部, surveyed 1922, revised 1927–31, public domain,
14640×11218 px) is cut into three 1200 px crops, then each crop is shrunk 1×, 1.5×, 2×, 3× and 4×
(JPEG q75 after shrinking; 3.5× ≈ the NDL scans). At each level, run B (production: 2 offset-grid passes)
and B+Z (B plus spike 03's zoom view, all 3 views must agree).

No hand labels: the reference is OpenStreetMap, projected onto the sheet with its printed frame
(34°55'–35°00' N, 135°45'–135°52.5' E, Tokyo datum; checked ~40–200 m against known temples).

- verified: distinct OSM places whose name matches a model label within MATCH_PX (old and new
  character forms treated as equal). Places gone since the 1920s are not in OSM: unmatched labels
  are "unverified", not wrong.
- key found: of the OSM places that surely existed by 1931 (temples, shrines, imperial tombs,
  stations opened by 1931), how many have a model POI within MATCH_PX, and how many were read.

    uv run python -u spikes/04_quality_ladder/run.py

Writes data/processed/understanding/spike04/results.json and prints a table.
"""

from __future__ import annotations

import importlib.util
import io
import json
import math
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import store_raw_asset  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.contracts.map_annotation import POICandidate  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache  # noqa: E402
from urbex_mapping.understanding.merge import PageDetection, merge_detections  # noqa: E402

_spec = importlib.util.spec_from_file_location("spike03", ROOT / "spikes" / "03_zoom_view" / "run.py")
assert _spec and _spec.loader
spike03 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(spike03)

OUT = get_settings().processed_dir / "understanding" / "spike04"
UA = {"User-Agent": "urbex-mapping-research/0.1"}
IIIF = "https://stacks.stanford.edu/image/iiif/xk687yp0207%2Fxk687yp0207_00_0001"
CROPS = {"s1": (3700, 3900), "s2": (7000, 5000), "s3": (8100, 6300)}
CROP_PX = 1200
LEVELS = (1.0, 1.5, 2.0, 3.0, 4.0)
JPEG_QUALITY = 75
MATCH_PX = 350  # full-res px ≈ m; the projection is off by up to ~200 m
TITLE, YEAR = "二万五千分一地形圖 京都東南部", 1922

# Sheet frame (full-scan px) <-> Tokyo-datum degrees, then the usual Tokyo -> WGS84 approximation.
FRAME = (2000, 1096, 13240, 10244)
LAT0, LAT1, LON0, LON1 = 35.0, 34 + 55 / 60, 135.75, 135.875

OLD_TO_NEW = str.maketrans(
    "寶隨驛學黑舊廣國圖臺會藏傳嶋嶽龍澤濱邊齋櫻萬號樂禮靈鐵當稻佛德眞圓龜總條瀧壽榮豐將應攝濟縣廳燈勸覺滿惠嚴戰歸氣醫參單兒莊增獻淺稱",
    "宝随駅学黒旧広国図台会蔵伝島岳竜沢浜辺斎桜万号楽礼霊鉄当稲仏徳真円亀総条滝寿栄豊将応摂済県庁灯勧覚満恵厳戦帰気医参単児荘増献浅称",
)


def to_wgs84(px: float, py: float) -> tuple[float, float]:
    fx = (px - FRAME[0]) / (FRAME[2] - FRAME[0])
    fy = (py - FRAME[1]) / (FRAME[3] - FRAME[1])
    lat, lon = LAT0 + fy * (LAT1 - LAT0), LON0 + fx * (LON1 - LON0)
    return (
        lat - 0.00010695 * lat + 0.000017464 * lon + 0.0046017,
        lon - 0.000046038 * lat - 0.000083043 * lon + 0.01004,
    )


def to_sheet_px(lat: float, lon: float) -> tuple[float, float]:
    px, py = 7000.0, 5000.0
    for _ in range(30):
        a, b = to_wgs84(px, py)
        px += (lon - b) / (LON1 - LON0) * (FRAME[2] - FRAME[0])
        py += (lat - a) / (LAT1 - LAT0) * (FRAME[3] - FRAME[1])
    return px, py


def norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).translate(OLD_TO_NEW).replace(" ", "").replace("　", "")


def names_match(label: str, osm_name: str) -> bool:
    a, b = norm(label), norm(osm_name)
    return len(a) >= 2 and len(b) >= 2 and (a in b or b in a)


def _get(url: str, data: bytes | None = None) -> bytes:
    with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=UA), timeout=180) as r:
        body: bytes = r.read()
    return body


def fetch_crop(origin: tuple[int, int]) -> Image.Image:
    path = OUT / "crops" / f"stf_xk687yp0207_{origin[0]}_{origin[1]}_{CROP_PX}.jpg"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(_get(f"{IIIF}/{origin[0]},{origin[1]},{CROP_PX},{CROP_PX}/full/0/default.jpg"))
        time.sleep(1)
    return Image.open(path).convert("RGB")


def osm_places() -> list[dict[str, Any]]:
    """Named OSM places around the crops, with Wikidata opening dates for stations (cached)."""
    path = OUT / "osm.json"
    if path.exists():
        cached: list[dict[str, Any]] = json.loads(path.read_text("utf-8"))
        return cached
    corners = [to_wgs84(ox + dx, oy + dy) for ox, oy in CROPS.values() for dx in (0, CROP_PX) for dy in (0, CROP_PX)]
    m = 0.004
    bb = (
        f"{min(c[0] for c in corners) - m},{min(c[1] for c in corners) - m},"
        f"{max(c[0] for c in corners) + m},{max(c[1] for c in corners) + m}"
    )
    query = f"""[out:json][timeout:90];
(nwr["amenity"="place_of_worship"]["name"]({bb});
 nwr["historic"~"tomb|memorial|monument|castle|archaeological_site|ruins"]["name"]({bb});
 nwr["railway"="station"]["name"]({bb});
 nwr["amenity"~"school|university|police|post_office|hospital|townhall"]["name"]({bb});
 nwr["bridge"]["name"]({bb});
 nwr["natural"~"peak|water"]["name"]({bb});
 nwr["landuse"="cemetery"]["name"]({bb}););
out center tags;"""
    raw = json.loads(
        _get("https://overpass.private.coffee/api/interpreter", urllib.parse.urlencode({"data": query}).encode())
    )
    places: list[dict[str, Any]] = []
    for e in raw["elements"]:
        c, t = e.get("center") or e, e["tags"]
        px, py = to_sheet_px(c["lat"], c["lon"])
        places.append({"osm": f"{e['type']}/{e['id']}", "name": t["name"], "px": px, "py": py, "tags": t})
    tags = [p["tags"] for p in places]
    opened = _wikidata_opening_years([t["wikidata"] for t in tags if t.get("railway") == "station" and "wikidata" in t])
    for p in places:
        p["opened"] = opened.get(p["tags"].get("wikidata", ""))
    OUT.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(places, ensure_ascii=False, indent=1), "utf-8")
    return places


def _wikidata_opening_years(qids: list[str]) -> dict[str, int]:
    if not qids:
        return {}
    url = "https://www.wikidata.org/w/api.php?" + urllib.parse.urlencode(
        {"action": "wbgetentities", "ids": "|".join(qids), "props": "claims", "format": "json"}
    )
    out: dict[str, int] = {}
    for qid, ent in json.loads(_get(url))["entities"].items():
        for prop in ("P1619", "P571"):
            for claim in ent.get("claims", {}).get(prop, []):
                value = claim["mainsnak"].get("datavalue", {}).get("value", {})
                if "time" in value:
                    out[qid] = min(out.get(qid, 9999), int(value["time"][1:5]))
    return out


def key_places(places: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Places that surely existed by 1931: notable temples/shrines, imperial tombs, old stations; deduped."""
    keep: list[dict[str, Any]] = []
    for p in places:
        t = p["tags"]
        old_station = t.get("railway") == "station" and p["opened"] is not None and p["opened"] <= 1931
        notable_shrine = t.get("amenity") == "place_of_worship" and "wikidata" in t
        tomb = "陵" in p["name"] and t.get("historic") in {"tomb", "archaeological_site"}
        kind = "station" if old_station else "worship" if notable_shrine else "tomb" if tomb else None
        if kind and not any(
            k["kind"] == kind
            and norm(p["name"]) == norm(k["name"])
            and math.dist((p["px"], p["py"]), (k["px"], k["py"])) < MATCH_PX
            for k in keep
        ):
            keep.append({**p, "kind": kind})
    return keep


def degraded(crop: Image.Image, factor: float) -> Image.Image:
    if factor == 1.0:
        return crop
    size = round(CROP_PX / factor)
    small = crop.resize((size, size), Image.Resampling.LANCZOS)
    buffer = io.BytesIO()
    small.save(buffer, "JPEG", quality=JPEG_QUALITY)
    return Image.open(io.BytesIO(buffer.getvalue())).convert("RGB")


Place = dict[str, Any]


def score(
    pois: list[POICandidate], origin: tuple[int, int], factor: float, places: list[Place], keys: list[Place]
) -> dict[str, Any]:
    def sheet(p: POICandidate) -> tuple[float, float]:
        return origin[0] + p.pixel_xy[0] * factor, origin[1] + p.pixel_xy[1] * factor

    accepted = [p for p in pois if p.review_status == "auto_accepted"]
    verified: dict[str, str] = {}
    unverified: list[str] = []
    for p in accepted:
        if not p.label_text:
            continue
        hits = [
            q for q in places
            if names_match(p.label_text, q["name"]) and math.dist(sheet(p), (q["px"], q["py"])) <= MATCH_PX
        ]  # fmt: skip
        if hits:
            verified.setdefault(hits[0]["name"], p.label_text)
        else:
            unverified.append(p.label_text)
    found = read = 0
    for k in keys:
        near = [p for p in accepted if math.dist(sheet(p), (k["px"], k["py"])) <= MATCH_PX]
        found += bool(near)
        read += any(p.label_text and names_match(p.label_text, k["name"]) for p in near)
    return {
        "pois": len(pois),
        "accepted": len(accepted),
        "verified": len(verified),
        "verified_pairs": verified,
        "unverified": unverified,
        "key_found": found,
        "key_read": read,
        "keys": len(keys),
    }


def main() -> None:
    llm = ClaudeCli("opus", effort="medium")
    cache = ResponseCache(OUT / "llm_cache")
    places = osm_places()
    results: dict[str, Any] = {}
    for cid, origin in CROPS.items():
        inside = [
            q for q in places
            if origin[0] <= q["px"] < origin[0] + CROP_PX and origin[1] <= q["py"] < origin[1] + CROP_PX
        ]  # fmt: skip
        keys = key_places(inside)
        print(cid, "key places:", [k["name"] for k in keys], flush=True)
        crop = fetch_crop(origin)
        for factor in LEVELS:
            page = degraded(crop, factor)
            raw = OUT / "raw" / f"{cid}_x{factor}"
            asset = store_raw_asset(raw, page, source_ref=f"spike04:{cid}:x{factor}", title=TITLE, edition_year=YEAR)
            prefix = asset.content_hash[:12]
            base = spike03.baseline_detections(page, asset, llm, cache)
            zoom = [
                PageDetection(2, i, x, y, d)
                for i, box in enumerate(spike03._windows(*page.size))
                for x, y, d in spike03.zoomed(page, box, asset, llm, cache, salt="zoom")
            ]
            b = merge_detections(base, passes=2, id_prefix=prefix)
            bz = spike03.with_accept_rule(merge_detections(base + zoom, passes=3, id_prefix=prefix), 1.0)
            row = {"B": score(b, origin, factor, places, keys), "B+Z": score(bz, origin, factor, places, keys)}
            results[f"{cid} x{factor}"] = row
            brief = {
                v: {k: s[k] for k in ("accepted", "verified", "key_found", "key_read", "keys")} for v, s in row.items()
            }
            print(cid, f"x{factor}", page.size[0], json.dumps(brief, ensure_ascii=False), flush=True)
            (OUT / "results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main()
