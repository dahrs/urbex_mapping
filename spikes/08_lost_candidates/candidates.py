"""Spike 08: first lost-structure candidates on one sheet (stage 4 preview). No model calls.

Input: spike 07's annotation of the Stanford 京都東南部 sheet and its fit (anchors → affine). Each POI is
warped to WGS84 and compared with today's OpenStreetMap features of the matching kind:

- anchor: used to fit the sheet (spec §4: never reported as matched or missing);
- by name: an OSM feature with the same name (modern forms, "?" wildcard) within 2 × radius — still there; a
  partial match (one name inside the other) counts only when the feature is of the same kind;
- by kind: no name match, but an OSM feature of the same kind within the radius — probably still there
  (renamed, or OSM has it unnamed);
- missing: a kind we can compare, and nothing of that kind within the radius — a lost-structure candidate;
- unclear: a kind with no OSM counterpart (other, building, spot heights …), or no label and no symbol.

The radius is the fit's 90th-percentile leave-one-out anchor residual. POIs in review (found by one pass
only, or the passes disagreed) are kept but flagged: their detection itself is not confirmed.
Writes lost_candidates.geojson (QGIS-loadable) and lost_candidates.json under spike07's output dir.

    uv run python -u spikes/08_lost_candidates/candidates.py
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from urbex_mapping.contracts.map_annotation import ICON_GROUPS, MapAnnotation  # noqa: E402


def _load_spike07() -> Any:
    spec = importlib.util.spec_from_file_location("georef07", ROOT / "spikes" / "07_sheet_georef" / "georef.py")
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules["georef07"] = module
    spec.loader.exec_module(module)
    return module


g7 = _load_spike07()
OUT = g7.OUT

# icon_class → OSM kind. Classes without an entry have no reliable modern counterpart (unclear).
KIND_OF_CLASS = {
    "temple": "temple",
    "shrine": "shrine",
    "church": "church",
    "tomb": "tomb",
    "cemetery": "cemetery",
    "castle_site": "historic",
    "ruins": "historic",
    "monument": "historic",
    "military": "military",
    "school": "school",
    "government": "government",
    "police": "police",
    "post_office": "post_office",
    "hospital": "hospital",
    "factory": "industrial",
    "mine": "mine",
    "power_station": "power",
    "station": "station",
    "bridge": "bridge",
    "tunnel": "tunnel",
    "pond": "water",
    "dam": "water",
    "river": "waterway",
    "waterfall": "waterway",
    "mountain": "peak",
    "pass": "peak",
    "park": "park",
    "forest": "forest",
}
# Tomb-like kinds also count as each other: OSM maps imperial mausoleums as tombs, cemeteries or sites.
COMPATIBLE = {
    "tomb": {"tomb", "cemetery", "historic"},
    "cemetery": {"cemetery", "tomb"},
    "historic": {"historic", "tomb"},
}
PRIORITY = {  # spec §4: lost buildings and sites first, terrain change last
    "religious": 1,
    "burial": 1,
    "historic": 1,
    "military": 1,
    "civic": 1,
    "industry": 1,
    "transport": 2,
    "water": 3,
    "coast": 3,
    "landform": 3,
    "land_cover": 3,
    "other": 3,
}


QUERIES = {  # several small queries: one big union came back silently truncated (no ponds at all)
    "worship": ('nwr["amenity"="place_of_worship"]', 'nwr["building"~"^(temple|shrine|church)$"]'),
    "historic": ('nwr["historic"]["historic"!="memorial"]', 'nwr["landuse"="cemetery"]', 'nwr["amenity"="grave_yard"]'),
    "civic": (
        'nwr["amenity"~"^(school|university|college|kindergarten|townhall|police|post_office|hospital|clinic|prison|courthouse)$"]',
        'nwr["office"="government"]',
    ),
    "industry": (
        'nwr["landuse"~"^(military|industrial|quarry)$"]',
        'nwr["man_made"="works"]',
        'nwr["building"="industrial"]',
        'nwr["power"~"^(plant|substation)$"]',
    ),
    "transport": (
        'nwr["railway"~"^(station|halt)$"]',
        'way["bridge"]["name"]',
        'nwr["man_made"="bridge"]',
        'way["tunnel"]["name"]',
    ),
    "nature": (
        'nwr["natural"~"^(water|peak|saddle)$"]',
        'way["waterway"~"^(river|stream|canal)$"]["name"]',
        'node["waterway"="waterfall"]',
        'nwr["leisure"="park"]',
        'nwr["landuse"="forest"]["name"]',
    ),
}


def _overpass(query: str) -> dict[str, Any]:
    for attempt, endpoint in enumerate(g7.OVERPASS * 4):
        request = urllib.request.Request(
            endpoint,
            data=urllib.parse.urlencode({"data": query}).encode(),
            headers={"User-Agent": "urbex-mapping-research/0.1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                raw: dict[str, Any] = json.loads(response.read())
        except (urllib.error.URLError, json.JSONDecodeError) as err:
            print(f"overpass {endpoint} failed ({err}), retrying", flush=True)
            time.sleep(30 * (attempt + 1))
            continue
        if raw.get("remark"):  # a runtime error or timeout: the answer is partial
            print(f"overpass {endpoint} partial ({raw['remark']}), retrying", flush=True)
            time.sleep(30 * (attempt + 1))
            continue
        return raw
    raise RuntimeError("all Overpass attempts failed")


def osm_kinds(bbox: tuple[float, float, float, float]) -> list[dict[str, Any]]:
    path = OUT / "osm_kinds.json"
    if path.exists():
        cached: list[dict[str, Any]] = json.loads(path.read_text("utf-8"))
        return cached
    bb = ",".join(f"{v:.4f}" for v in bbox)
    elements: dict[str, dict[str, Any]] = {}
    for name, clauses in QUERIES.items():
        body = "".join(f"{c}({bb});" for c in clauses)
        part = OUT / f"osm_part_{name}.json"
        if part.exists():
            raw = json.loads(part.read_text("utf-8"))
        else:
            raw = _overpass(f"[out:json][timeout:180];({body});out tags bb;")
            part.write_text(json.dumps(raw, ensure_ascii=False), "utf-8")
            time.sleep(5)
        print(f"osm {name}: {len(raw['elements'])}", flush=True)
        for e in raw["elements"]:
            elements[f"{e['type']}/{e['id']}"] = e
    features = []
    for e in elements.values():
        kinds = sorted(_kinds(e.get("tags", {})))
        if not kinds:
            continue
        b = e.get("bounds")  # `out bb`: ways and relations get bounds only ("center" and "bb" exclude each other)
        centre = (
            e
            if "lat" in e
            else ({"lat": (b["minlat"] + b["maxlat"]) / 2, "lon": (b["minlon"] + b["maxlon"]) / 2} if b else {})
        )
        if "lat" not in centre:
            continue
        bounds = e.get("bounds") or {
            "minlat": centre["lat"],
            "maxlat": centre["lat"],
            "minlon": centre["lon"],
            "maxlon": centre["lon"],
        }
        features.append(
            {
                "osm": f"{e['type']}/{e['id']}",
                "name": e.get("tags", {}).get("name"),
                "kinds": kinds,
                "lat": centre["lat"],
                "lon": centre["lon"],
                "bounds": [bounds["minlat"], bounds["minlon"], bounds["maxlat"], bounds["maxlon"]],
            }
        )
    path.write_text(json.dumps(features, ensure_ascii=False), "utf-8")
    return features


def _kinds(t: dict[str, str]) -> set[str]:
    k: set[str] = set()
    religion = t.get("religion")
    if t.get("amenity") == "place_of_worship" or t.get("building") in ("temple", "shrine", "church"):
        k.add({"buddhist": "temple", "shinto": "shrine", "christian": "church"}.get(religion or "", "temple"))
        if t.get("building") in ("shrine", "temple", "church"):
            k.add(str(t["building"]))
        if religion is None:  # untagged religion: either kind
            k |= {"temple", "shrine"}
    historic = t.get("historic")
    if historic:
        k.add("historic")
        if historic in ("archaeological_site", "tomb"):
            k.add("tomb")
        if historic == "wayside_shrine":
            k |= {"shrine", "temple"}
    if t.get("landuse") == "cemetery" or t.get("amenity") == "grave_yard":
        k.add("cemetery")
    simple = {
        ("landuse", "military"): "military",
        ("landuse", "industrial"): "industrial",
        ("building", "industrial"): "industrial",
        ("man_made", "works"): "industrial",
        ("landuse", "quarry"): "mine",
        ("landuse", "forest"): "forest",
        ("natural", "wood"): "forest",
        ("amenity", "townhall"): "government",
        ("amenity", "prison"): "government",
        ("amenity", "courthouse"): "government",
        ("office", "government"): "government",
        ("amenity", "police"): "police",
        ("amenity", "post_office"): "post_office",
        ("amenity", "hospital"): "hospital",
        ("amenity", "clinic"): "hospital",
        ("man_made", "bridge"): "bridge",
        ("natural", "water"): "water",
        ("natural", "peak"): "peak",
        ("natural", "saddle"): "peak",
        ("leisure", "park"): "park",
    }
    k |= {kind for (key, value), kind in simple.items() if t.get(key) == value}
    if t.get("amenity") in ("school", "university", "college", "kindergarten"):
        k.add("school")
    if t.get("power") in ("plant", "substation"):
        k.add("power")
    if t.get("railway") in ("station", "halt"):
        k.add("station")
    if t.get("bridge") and t.get("bridge") != "no":
        k.add("bridge")
    if t.get("tunnel") and t.get("tunnel") != "no":
        k.add("tunnel")
    if t.get("waterway"):
        k.add("waterway")
    return k


def _distance_m(lat: float, lon: float, f: dict[str, Any]) -> float:
    """Metres from a point to a feature's bounding box (0 inside): area features are matched by extent."""
    s, w, n, e = f["bounds"]
    clat, clon = min(max(lat, s), n), min(max(lon, w), e)
    x, y = g7.to_m(lat, lon)
    cx, cy = g7.to_m(clat, clon)
    return math.dist((x, y), (cx, cy))


def from_m(x: float, y: float) -> tuple[float, float]:
    return g7.ORIGIN[0] + y / g7.M_PER_DEG_LAT, g7.ORIGIN[1] + x / g7.M_PER_DEG_LON


def classify(
    annotation: MapAnnotation, features: list[dict[str, Any]], fit: Any, radius_m: float
) -> list[dict[str, Any]]:
    anchor_ids = {p.poi_id: c[2] for p, c in fit.anchors}
    rows = []
    for poi in annotation.pois:
        px, py = poi.pixel_xy
        lat, lon = from_m(*g7.apply(fit.matrix, px, py))
        kind = KIND_OF_CLASS.get(poi.icon_class)
        label = poi.label_text
        row: dict[str, Any] = {
            "poi_id": poi.poi_id,
            "label": label,
            "icon_class": poi.icon_class,
            "group": ICON_GROUPS[poi.icon_class],
            "symbol": poi.symbol,
            "description": poi.description,
            "review": poi.review_status,
            "confidence": poi.confidence,
            "pixel_xy": [px, py],
            "lat": round(lat, 6),
            "lon": round(lon, 6),
            "inside_frame": g7.inside_frame(px, py),
        }
        named = None
        if label and g7.legible(label) >= 2:
            named = min(
                (
                    (d, f)
                    for f in features
                    if f["name"]
                    and g7.matches(label, f["name"], wildcards=True)
                    # a partial match must also be the same kind: 清閑寺 is not 清閑寺横断地下道 (an underpass)
                    and (
                        g7._key(label) == g7._key(f["name"])
                        or (kind and COMPATIBLE.get(kind, {kind}) & set(f["kinds"]))
                    )
                    for d in [_distance_m(lat, lon, f)]
                    if d <= 2 * radius_m
                ),
                default=None,
                key=lambda t: t[0],
            )
        same_kind = None
        if kind:
            accept = COMPATIBLE.get(kind, {kind})
            same_kind = min(
                ((d, f) for f in features if accept & set(f["kinds"]) for d in [_distance_m(lat, lon, f)]),
                default=None,
                key=lambda t: t[0],
            )
        if same_kind:
            row["nearest_same_kind_m"] = round(same_kind[0])
            row["nearest_same_kind"] = same_kind[1]["name"] or same_kind[1]["osm"]
        if poi.poi_id in anchor_ids:
            row["status"], row["osm_match"] = "anchor", anchor_ids[poi.poi_id]
        elif named:
            row["status"], row["osm_match"], row["osm_distance_m"] = "by_name", named[1]["name"], round(named[0])
        elif not kind or (not label and not poi.symbol):
            row["status"] = "unclear"
        elif same_kind and same_kind[0] <= radius_m:
            row["status"] = "by_kind"
        else:
            row["status"] = "missing"
        row["priority"] = PRIORITY[row["group"]] if row["status"] == "missing" else None
        rows.append(row)
    return rows


def main() -> None:
    annotation = MapAnnotation.model_validate_json((OUT / "annotation.json").read_text("utf-8"))
    gazetteer = json.loads((OUT / "osm_corners.json").read_text("utf-8"))
    places = g7.candidates(annotation, gazetteer, wildcards=True)
    fit = g7.ransac(places, seed_from_ambiguous=False)
    assert fit is not None
    radius_m = float(np.percentile(g7.loo(fit, tps=None), 90))
    corners = [g7.frame_wgs84(x / g7.HALF, y / g7.HALF) for x, y in g7.CORNERS_FULL.values()]
    pad = 0.01
    bbox = (
        min(c[0] for c in corners) - pad,
        min(c[1] for c in corners) - pad,
        max(c[0] for c in corners) + pad,
        max(c[1] for c in corners) + pad,
    )
    features = osm_kinds(bbox)
    rows = classify(annotation, features, fit, radius_m)
    print(f"anchors {len(fit.anchors)}, radius (LOO p90) {radius_m:.0f} m, OSM features {len(features)}")
    print("all:", Counter(r["status"] for r in rows))
    print("accepted:", Counter(r["status"] for r in rows if r["review"] == "auto_accepted"))
    missing = sorted(
        (r for r in rows if r["status"] == "missing"), key=lambda r: (r["priority"], r["review"] != "auto_accepted")
    )
    for r in missing:
        print(
            f"  p{r['priority']} {r['review'][:4]} {r['icon_class']:<11} {r['label'] or '-':<10} "
            f"nearest {r.get('nearest_same_kind_m', '-')} m  {r['description']}"
        )
    (OUT / "lost_candidates.json").write_text(
        json.dumps({"radius_m": radius_m, "fit": fit.matrix.tolist(), "rows": rows}, ensure_ascii=False, indent=1),
        "utf-8",
    )
    geojson = {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [r["lon"], r["lat"]]},
                "properties": {k: v for k, v in r.items() if k not in ("lat", "lon")},
            }
            for r in rows
        ],
    }
    (OUT / "lost_candidates.geojson").write_text(json.dumps(geojson, ensure_ascii=False), "utf-8")


if __name__ == "__main__":
    main()
