"""Position check and fit (ROADMAP stage 3 plan, step 3; spike 07).

RANSAC over similarity transforms (pixel → local metres) from pairs of unique candidates, kept only
when plausible for a north-up survey sheet; a place is an inlier when any of its candidates lands
within `inlier_m`. The best hypothesis (most inliers, then smallest total error) is refined by two
affine least-squares refits on its inliers. A thin-plate spline was not better than the affine on a
survey sheet (spike 07: leave-one-out 107 vs 110 m), so the sheet-wide affine is the transform.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass

import numpy as np
import numpy.typing as npt

from urbex_mapping.georeference.anchors import Candidate, Place

Matrix = npt.NDArray[np.float64]  # 2×3: [x_m, y_m] = M @ [px, py, 1]

INLIER_M = 250.0  # a label sits beside its feature, ~40–200 m from the feature's OSM point (spike 04)
MAX_ROTATION_DEG = 20.0
SCALE_RANGE_M_PER_PX = (0.2, 50.0)
HYPOTHESES = 4000
MIN_INLIERS = 3  # an affine needs 3 points
SEED = 7  # deterministic: the same inputs always give the same fit


@dataclass(frozen=True)
class Anchor:
    place: Place
    candidate: Candidate


@dataclass(frozen=True)
class Fit:
    matrix: Matrix
    anchors: tuple[Anchor, ...]


def apply(m: Matrix, px: float, py: float) -> tuple[float, float]:
    return float(m[0, 0] * px + m[0, 1] * py + m[0, 2]), float(m[1, 0] * px + m[1, 1] * py + m[1, 2])


def similarity(p: Matrix, q: Matrix) -> Matrix:
    """The similarity mapping 2 pixel points (rows of `p`) onto 2 metric points (`q`). Pixel y points down,
    metric y up, so pixels are mirrored first. All-NaN when the pixel points coincide."""
    zp = complex(p[0, 0], -p[0, 1]), complex(p[1, 0], -p[1, 1])
    zq = complex(q[0, 0], q[0, 1]), complex(q[1, 0], q[1, 1])
    if zp[0] == zp[1]:
        return np.full((2, 3), np.nan)
    a = (zq[1] - zq[0]) / (zp[1] - zp[0])
    b = zq[0] - a * zp[0]
    return np.array([[a.real, a.imag, b.real], [a.imag, -a.real, b.imag]])


def plausible(m: Matrix) -> bool:
    """North-up within MAX_ROTATION_DEG, at a map-like scale."""
    if not np.all(np.isfinite(m)):
        return False
    scale = math.hypot(m[0, 0], m[1, 0])
    angle = math.degrees(math.atan2(m[1, 0], m[0, 0]))
    return SCALE_RANGE_M_PER_PX[0] <= scale <= SCALE_RANGE_M_PER_PX[1] and abs(angle) <= MAX_ROTATION_DEG


def affine(src: Matrix, dst: Matrix) -> Matrix:
    """Least-squares affine from pixel rows `src` to metric rows `dst` (needs ≥3 non-collinear points)."""
    a = np.hstack([src, np.ones((len(src), 1))])
    solution, *_ = np.linalg.lstsq(a, dst, rcond=None)
    return np.asarray(solution.T, dtype=np.float64)


def inliers(m: Matrix, places: list[Place], inlier_m: float = INLIER_M) -> list[Anchor]:
    """Each place whose nearest candidate is within `inlier_m` of where `m` puts it."""
    out = []
    for place in places:
        x, y = apply(m, *place.poi.pixel_xy)
        nearest = min(place.candidates, key=lambda c: math.dist((x, y), (c.x_m, c.y_m)))
        if math.dist((x, y), (nearest.x_m, nearest.y_m)) <= inlier_m:
            out.append(Anchor(place, nearest))
    return out


def ransac(places: list[Place], *, inlier_m: float = INLIER_M, hypotheses: int = HYPOTHESES) -> Fit | None:
    """The largest geometrically consistent set of places, or None with fewer than MIN_INLIERS."""
    seeds = [(p, c) for p in places if p.unique for c in p.candidates]
    if len(seeds) < 2:
        return None
    rng = random.Random(SEED)
    best: tuple[int, float, Matrix] | None = None
    for _ in range(hypotheses):
        (pa, ca), (pb, cb) = rng.sample(seeds, 2)
        m = similarity(
            np.array([pa.poi.pixel_xy, pb.poi.pixel_xy], dtype=np.float64),
            np.array([[ca.x_m, ca.y_m], [cb.x_m, cb.y_m]], dtype=np.float64),
        )
        if not plausible(m):
            continue
        found = inliers(m, places, inlier_m)
        error = sum(math.dist(apply(m, *a.place.poi.pixel_xy), (a.candidate.x_m, a.candidate.y_m)) for a in found)
        if best is None or (len(found), -error) > (best[0], -best[1]):
            best = (len(found), error, m)
    if best is None or best[0] < MIN_INLIERS:
        return None
    m = best[2]
    for _ in range(2):
        anchors = inliers(m, places, inlier_m)
        if len(anchors) < MIN_INLIERS:
            return None
        m = affine(_pixels(anchors), _metres(anchors))
    return Fit(m, tuple(inliers(m, places, inlier_m)))


def leave_one_out(anchors: tuple[Anchor, ...]) -> list[float]:
    """Per anchor, metres between it and the affine fitted on the others (spec §3); needs ≥4 anchors."""
    if len(anchors) <= MIN_INLIERS:
        raise ValueError(f"leave-one-out needs more than {MIN_INLIERS} anchors, got {len(anchors)}")
    src, dst = _pixels(anchors), _metres(anchors)
    errors = []
    for i in range(len(anchors)):
        keep = np.arange(len(anchors)) != i
        errors.append(math.dist(apply(affine(src[keep], dst[keep]), *src[i]), tuple(dst[i])))
    return errors


def _pixels(anchors: list[Anchor] | tuple[Anchor, ...]) -> Matrix:
    return np.array([a.place.poi.pixel_xy for a in anchors], dtype=np.float64)


def _metres(anchors: list[Anchor] | tuple[Anchor, ...]) -> Matrix:
    return np.array([[a.candidate.x_m, a.candidate.y_m] for a in anchors], dtype=np.float64)
