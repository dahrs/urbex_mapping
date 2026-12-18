"""Spike 07, part 2: georeference a sheet from its own names (stage 3, ROADMAP plan). No model calls.

Input: part 1's annotations of the Stanford sheet (7320 px wide). Reference: OpenStreetMap named
places. Truth: the sheet's printed corners (34°55'–35°00' N, 135°45'10.4"–135°52'40.4" E, Tokyo
datum, read off the scan), used ONLY for scoring — the fit never sees it, except as the "printed corners" prior below.

1. Prior (where to search the gazetteer):
   - corners: the printed frame's extent + 2 km (the sheet has printed corner coordinates);
   - region: no corners, only "somewhere around Kyoto" (34.80–35.15 N, 135.60–136.00 E, ~35 km).
2. Candidates: each accepted label with ≥2 legible characters is matched to OSM names in the prior
   area — equal after modern character forms (and a trailing 駅 dropped), "?" as a one-character
   wildcard, or one name containing the other (≥3 characters).
3. Common names: a label with exactly one candidate is "unique"; only unique matches seed the fit.
   Ambiguous ones (e.g. three 八幡神社) can join only as inliers of a fit made from unique ones.
4. RANSAC: similarity transforms (north-up ±20°, 0.2–50 m/px) from pairs of unique matches; a
   place is an inlier when any of its candidates is within INLIER_M; then an affine refit on the
   inliers (twice). Leave-one-out residuals give each anchor's uncertainty.
5. Error: fitted vs printed-frame position over a grid of the map area (median / p90 / max, m).
   A thin-plate spline (smoothed) is compared to the affine by leave-one-out error.

Ablations: without the judge (same detections), without "?" wildcards, without the common-name
rule (ambiguous matches also seed the fit).

    uv run python -u spikes/07_sheet_georef/georef.py
"""

from __future__ import annotations

import json
import math
import random
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from urbex_mapping.common.cjk import modern_forms  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.contracts.map_annotation import ILLEGIBLE_CHAR, MapAnnotation  # noqa: E402

OUT = get_settings().processed_dir / "understanding" / "spike07"
HALF = 2.0  # the annotation is of the half-size scan
# The map's corners in the full scan (centre of the neatline, read at 8×, ±2 px) and their printed
# coordinates (Tokyo datum): 135°45'10.4"–135°52'40.4" E, 34°55'–35°00' N. The scan is slightly
# skewed (the left edge drifts 79 px over the height), so the frame is a 4-corner homography.
CORNERS_FULL = {"tl": (2271, 1280), "tr": (13047, 1308), "bl": (2192, 10029), "br": (12995, 10054)}
LON_W, LON_E = 135 + 45 / 60 + 10.4 / 3600, 135 + 52 / 60 + 40.4 / 3600
LAT_N, LAT_S = 35.0, 34 + 55 / 60
CORNER_LONLAT = {"tl": (LON_W, LAT_N), "tr": (LON_E, LAT_N), "bl": (LON_W, LAT_S), "br": (LON_E, LAT_S)}
PRIORS = {
    "corners": None,  # computed from the frame + 2 km
    "region": (34.80, 135.60, 35.15, 136.00),
}
# overpass-api.de's robots.txt disallows /api/ (checked after these results were cached): mirrors that allow it.
OVERPASS = ("https://overpass.private.coffee/api/interpreter", "https://overpass.kumi.systems/api/interpreter")
INLIER_M = 250.0  # labels sit beside their feature: ~40–200 m off (spike 04)
SEED = 7
HYPOTHESES = 4000


# ---- truth: the printed frame -----------------------------------------------------------------


def _homography(src: list[tuple[float, float]], dst: list[tuple[float, float]]) -> np.ndarray:
    rows, rhs = [], []
    for (x, y), (u, v) in zip(src, dst, strict=True):
        rows.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        rows.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        rhs += [u, v]
    h = np.linalg.solve(np.array(rows, dtype=float), np.array(rhs, dtype=float))
    return np.append(h, 1.0).reshape(3, 3)


_KEYS = ("tl", "tr", "bl", "br")
_PX_TO_TOKYO = _homography([CORNERS_FULL[k] for k in _KEYS], [CORNER_LONLAT[k] for k in _KEYS])
_TOKYO_TO_PX = np.linalg.inv(_PX_TO_TOKYO)


def _project(h: np.ndarray, x: float, y: float) -> tuple[float, float]:
    u, v, w = h @ np.array([x, y, 1.0])
    return float(u / w), float(v / w)


def tokyo_to_wgs84(lat: float, lon: float) -> tuple[float, float]:
    return (
        lat - 0.00010695 * lat + 0.000017464 * lon + 0.0046017,
        lon - 0.000046038 * lat - 0.000083043 * lon + 0.01004,
    )


def frame_wgs84(px: float, py: float) -> tuple[float, float]:
    """Half-scan px → WGS84 (lat, lon) through the printed corners (Tokyo datum + approximation)."""
    lon, lat = _project(_PX_TO_TOKYO, px * HALF, py * HALF)
    return tokyo_to_wgs84(lat, lon)


def frame_px(u: float, v: float) -> tuple[float, float]:
    """Half-scan px of the point at fraction (u, v) of the frame (0,0 = north-west corner)."""
    x, y = _project(_TOKYO_TO_PX, LON_W + u * (LON_E - LON_W), LAT_N + v * (LAT_S - LAT_N))
    return x / HALF, y / HALF


def inside_frame(px: float, py: float) -> bool:
    lon, lat = _project(_PX_TO_TOKYO, px * HALF, py * HALF)
    return LON_W <= lon <= LON_E and LAT_S <= lat <= LAT_N


# ---- local metric coordinates -----------------------------------------------------------------

ORIGIN = (34.958, 135.81)
M_PER_DEG_LAT = 111_320.0
M_PER_DEG_LON = 111_320.0 * math.cos(math.radians(ORIGIN[0]))


def to_m(lat: float, lon: float) -> tuple[float, float]:
    return (lon - ORIGIN[1]) * M_PER_DEG_LON, (lat - ORIGIN[0]) * M_PER_DEG_LAT


# ---- gazetteer ----------------------------------------------------------------------------------


def osm(bbox: tuple[float, float, float, float], name: str) -> list[dict[str, Any]]:
    path = OUT / f"osm_{name}.json"
    if path.exists():
        cached: list[dict[str, Any]] = json.loads(path.read_text("utf-8"))
        return cached
    bb = ",".join(f"{v:.4f}" for v in bbox)
    query = f"""[out:json][timeout:180];
(nwr["amenity"="place_of_worship"]["name"]({bb});
 nwr["historic"]["name"]({bb});
 nwr["railway"~"^(station|halt)$"]["name"]({bb});
 nwr["amenity"~"^(school|university|police|post_office|hospital|townhall)$"]["name"]({bb});
 nwr["bridge"]["name"]({bb});
 nwr["natural"~"^(peak|water|spring)$"]["name"]({bb});
 nwr["landuse"="cemetery"]["name"]({bb}););
out center tags;"""
    raw: dict[str, Any] = {}
    for attempt, endpoint in enumerate([OVERPASS[0], OVERPASS[1], OVERPASS[0], OVERPASS[1]]):
        request = urllib.request.Request(
            endpoint,
            data=urllib.parse.urlencode({"data": query}).encode(),
            headers={"User-Agent": "urbex-mapping-research/0.1"},
        )
        try:
            with urllib.request.urlopen(request, timeout=300) as response:
                raw = json.loads(response.read())
            break
        except (urllib.error.URLError, json.JSONDecodeError) as err:  # busy servers: 502/504, HTML error pages
            print(f"overpass {endpoint} failed ({err}), retrying", flush=True)
            time.sleep(30 * (attempt + 1))
    else:
        raise RuntimeError("all Overpass attempts failed")
    places = [
        {"name": e["tags"]["name"], "lat": (e.get("center") or e)["lat"], "lon": (e.get("center") or e)["lon"]}
        for e in raw["elements"]
    ]
    path.write_text(json.dumps(places, ensure_ascii=False), "utf-8")
    return places


# ---- matching -----------------------------------------------------------------------------------


def _key(text: str) -> str:
    k = modern_forms(text)
    return k[:-1] if len(k) > 2 and k.endswith("駅") else k


def legible(label: str) -> int:
    return sum(c != ILLEGIBLE_CHAR for c in label)


def matches(label: str, name: str, *, wildcards: bool) -> bool:
    a, b = _key(label), _key(name)
    if ILLEGIBLE_CHAR in a:
        return wildcards and len(a) == len(b) and all(x in (ILLEGIBLE_CHAR, y) for x, y in zip(a, b, strict=True))
    if a == b:
        return True
    short, long_ = sorted((a, b), key=len)
    return len(short) >= 3 and short in long_


@dataclass(frozen=True)
class Place:
    poi_id: str
    label: str
    px: float
    py: float
    candidates: tuple[tuple[float, float, str], ...]  # metric x, y, OSM name


def candidates(annotation: MapAnnotation, gazetteer: list[dict[str, Any]], *, wildcards: bool) -> list[Place]:
    index: dict[str, list[dict[str, Any]]] = {}
    for g in gazetteer:
        index.setdefault(_key(g["name"])[:1], []).append(g)
    out = []
    for p in annotation.pois:
        label = p.label_text
        if p.review_status != "auto_accepted" or not label or legible(label) < 2:
            continue
        pool = gazetteer if label[0] == ILLEGIBLE_CHAR or len(_key(label)) >= 3 else index.get(_key(label)[:1], [])
        found = [g for g in pool if matches(label, g["name"], wildcards=wildcards)]
        merged: list[tuple[float, float, str]] = []
        for g in found:  # one candidate per place: OSM often maps a site several times
            x, y = to_m(g["lat"], g["lon"])
            if all(math.dist((x, y), c[:2]) > 150 for c in merged):
                merged.append((x, y, g["name"]))
        if merged:
            out.append(Place(p.poi_id, label, p.pixel_xy[0], p.pixel_xy[1], tuple(merged)))
    return out


# ---- transforms ---------------------------------------------------------------------------------


def similarity(p: np.ndarray, q: np.ndarray) -> np.ndarray:
    """2×3 matrix mapping 2 pixel points onto 2 metric points (pixel y down, metric y up)."""
    zp = complex(p[0, 0], -p[0, 1]), complex(p[1, 0], -p[1, 1])
    zq = complex(q[0, 0], q[0, 1]), complex(q[1, 0], q[1, 1])
    if zp[0] == zp[1]:
        return np.full((2, 3), np.nan)
    a = (zq[1] - zq[0]) / (zp[1] - zp[0])
    b = zq[0] - a * zp[0]
    return np.array([[a.real, a.imag, b.real], [a.imag, -a.real, b.imag]])


def plausible(m: np.ndarray) -> bool:
    if not np.all(np.isfinite(m)):
        return False
    scale = math.hypot(m[0, 0], m[1, 0])
    angle = math.degrees(math.atan2(m[1, 0], m[0, 0]))
    return 0.2 <= scale <= 50 and abs(angle) <= 20


def apply(m: np.ndarray, px: float, py: float) -> tuple[float, float]:
    x = m[0, 0] * px + m[0, 1] * py + m[0, 2]
    y = m[1, 0] * px + m[1, 1] * py + m[1, 2]
    return float(x), float(y)


def affine(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    a = np.hstack([src, np.ones((len(src), 1))])
    solution, *_ = np.linalg.lstsq(a, dst, rcond=None)
    return np.asarray(solution.T)


def tps_predict(src: np.ndarray, dst: np.ndarray, at: np.ndarray, smooth: float) -> np.ndarray:
    """Smoothed thin-plate spline (pixel → metric) fitted on src/dst, evaluated at `at`."""
    n = len(src)
    scale = np.ptp(src, axis=0).max() or 1.0
    s, t = src / scale, at / scale

    def kernel(a: np.ndarray, b: np.ndarray) -> np.ndarray:
        r2 = ((a[:, None, :] - b[None, :, :]) ** 2).sum(-1)
        with np.errstate(divide="ignore", invalid="ignore"):
            k = np.where(r2 > 0, r2 * np.log(r2) / 2, 0.0)
        return np.asarray(k)

    p = np.hstack([np.ones((n, 1)), s])
    lhs = np.zeros((n + 3, n + 3))
    lhs[:n, :n] = kernel(s, s) + smooth * np.eye(n)
    lhs[:n, n:] = p
    lhs[n:, :n] = p.T
    rhs = np.vstack([dst, np.zeros((3, 2))])
    coef = np.linalg.solve(lhs, rhs)
    return np.asarray(kernel(t, s) @ coef[:n] + np.hstack([np.ones((len(t), 1)), t]) @ coef[n:])


@dataclass
class Fit:
    matrix: np.ndarray
    anchors: list[tuple[Place, tuple[float, float, str]]]


def ransac(places: list[Place], *, seed_from_ambiguous: bool) -> Fit | None:
    rng = random.Random(SEED)
    seeds = [(p, c) for p in places for c in p.candidates if seed_from_ambiguous or len(p.candidates) == 1]
    if len(seeds) < 2:
        return None
    best: tuple[int, float, np.ndarray] | None = None
    for _ in range(HYPOTHESES):
        (pa, ca), (pb, cb) = rng.sample(seeds, 2)
        if pa.poi_id == pb.poi_id:
            continue
        m = similarity(np.array([[pa.px, pa.py], [pb.px, pb.py]]), np.array([ca[:2], cb[:2]]))
        if not plausible(m):
            continue
        count, error = _score(m, places)
        if best is None or (count, -error) > (best[0], -best[1]):
            best = (count, error, m)
    if best is None or best[0] < 3:
        return None
    m = best[2]
    for _ in range(2):  # affine refit on the inliers
        anchors = _inliers(m, places)
        if len(anchors) < 3:
            return None
        src = np.array([[p.px, p.py] for p, _ in anchors])
        dst = np.array([c[:2] for _, c in anchors])
        m = affine(src, dst)
    return Fit(m, _inliers(m, places))


def _inliers(m: np.ndarray, places: list[Place]) -> list[tuple[Place, tuple[float, float, str]]]:
    out = []
    for p in places:
        x, y = apply(m, p.px, p.py)
        near = min(p.candidates, key=lambda c: math.dist((x, y), c[:2]))
        if math.dist((x, y), near[:2]) <= INLIER_M:
            out.append((p, near))
    return out


def _score(m: np.ndarray, places: list[Place]) -> tuple[int, float]:
    inliers = _inliers(m, places)
    error = sum(math.dist(apply(m, p.px, p.py), c[:2]) for p, c in inliers)
    return len(inliers), error


def loo(fit: Fit, *, tps: float | None) -> list[float]:
    """Leave-one-out residual (m) of each anchor."""
    src = np.array([[p.px, p.py] for p, _ in fit.anchors])
    dst = np.array([c[:2] for _, c in fit.anchors])
    out = []
    for i in range(len(src)):
        keep = np.arange(len(src)) != i
        if tps is None:
            pred = apply(affine(src[keep], dst[keep]), *src[i])
        else:
            pred = tuple(tps_predict(src[keep], dst[keep], src[i : i + 1], tps)[0])
        out.append(math.dist(pred, dst[i]))
    return out


def error_vs_frame(fit: Fit) -> dict[str, float]:
    errors = []
    for gx in np.linspace(0.02, 0.98, 25):
        for gy in np.linspace(0.02, 0.98, 25):
            px, py = frame_px(gx, gy)
            errors.append(math.dist(apply(fit.matrix, px, py), to_m(*frame_wgs84(px, py))))
    e = np.array(errors)
    return {"median_m": float(np.median(e)), "p90_m": float(np.percentile(e, 90)), "max_m": float(e.max())}


# ---- run ----------------------------------------------------------------------------------------


def run(annotation: MapAnnotation, gazetteer: list[dict[str, Any]], *, wildcards: bool, rule: bool) -> dict[str, Any]:
    places = candidates(annotation, gazetteer, wildcards=wildcards)
    unique = sum(len(p.candidates) == 1 for p in places)
    fit = ransac(places, seed_from_ambiguous=not rule)
    result: dict[str, Any] = {"labelled_with_candidates": len(places), "unique": unique}
    if fit is None:
        return {**result, "fit": None}
    anchors_in_frame = sum(inside_frame(p.px, p.py) for p, _ in fit.anchors)
    res_affine = loo(fit, tps=None)
    res_tps = loo(fit, tps=1.0)
    truth_off = [
        math.dist(c[:2], to_m(*frame_wgs84(p.px, p.py))) for p, c in fit.anchors
    ]  # how far each anchor's OSM point is from where the frame puts its label
    return {
        **result,
        "anchors": len(fit.anchors),
        "anchors_outside_frame": len(fit.anchors) - anchors_in_frame,
        "error_vs_frame": error_vs_frame(fit),
        "loo_affine_median_m": float(np.median(res_affine)),
        "loo_tps_median_m": float(np.median(res_tps)),
        "anchor_label_offset_median_m": float(np.median(truth_off)),
        "anchor_list": [
            {"label": p.label, "osm": c[2], "loo_m": round(r), "candidates": len(p.candidates)}
            for (p, c), r in zip(fit.anchors, res_affine, strict=True)
        ],
        "rejected": sorted(
            {p.label for p in places if p.poi_id not in {a.poi_id for a, _ in fit.anchors} and len(p.candidates) == 1}
        ),
    }


def main() -> None:
    frame_corners = [frame_wgs84(x / HALF, y / HALF) for x, y in CORNERS_FULL.values()]
    pad = 0.02
    PRIORS["corners"] = (
        min(c[0] for c in frame_corners) - pad,
        min(c[1] for c in frame_corners) - pad,
        max(c[0] for c in frame_corners) + pad,
        max(c[1] for c in frame_corners) + pad,
    )
    annotations = {
        "judge": MapAnnotation.model_validate_json((OUT / "annotation.json").read_text("utf-8")),
        "no judge": MapAnnotation.model_validate_json((OUT / "annotation_no_judge.json").read_text("utf-8")),
    }
    results: dict[str, Any] = {}
    for prior, bbox in PRIORS.items():
        assert bbox is not None
        gazetteer = osm(bbox, prior)
        print(prior, "gazetteer:", len(gazetteer), flush=True)
        variants = {
            "full": ("judge", True, True),
            "no judge": ("no judge", True, True),
            "no ? wildcards": ("judge", False, True),
            "no common-name rule": ("judge", True, False),
        }
        for name, (which, wildcards, rule) in variants.items():
            r = run(annotations[which], gazetteer, wildcards=wildcards, rule=rule)
            results[f"{prior} / {name}"] = r
            brief = {k: v for k, v in r.items() if k not in ("anchor_list", "rejected")}
            print(f"{prior} / {name}:", json.dumps(brief, ensure_ascii=False), flush=True)
    (OUT / "georef_results.json").write_text(json.dumps(results, ensure_ascii=False, indent=1), "utf-8")


if __name__ == "__main__":
    main()
