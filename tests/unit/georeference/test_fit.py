from __future__ import annotations

import math

import numpy as np
import pytest

from tests.fakes import georef_poi, osm_feature
from urbex_mapping.georeference.anchors import Candidate, Place
from urbex_mapping.georeference.fit import (
    INLIER_M,
    affine,
    apply,
    leave_one_out,
    plausible,
    ransac,
    similarity,
)

SCALE = 2.0  # m/px


def _truth(px: float, py: float) -> tuple[float, float]:
    """A north-up sheet at 2 m/px, rotated 3°."""
    a = math.radians(3)
    x, y = SCALE * px, -SCALE * py
    return x * math.cos(a) - y * math.sin(a) + 1000, x * math.sin(a) + y * math.cos(a) - 500


def _place(n: int, xy: tuple[int, int], *spots: tuple[float, float]) -> Place:
    feature = osm_feature(n, f"place{n}", (0.0, 0.0))
    return Place(georef_poi(n, f"place{n}", xy), tuple(Candidate(x, y, feature) for x, y in spots))


def _grid(noise_m: float = 0.0) -> list[Place]:
    places = []
    for n in range(12):
        xy = (200 + (n % 4) * 1500, 300 + (n // 4) * 1600)
        x, y = _truth(*xy)
        places.append(_place(n, xy, (x + noise_m * (-1) ** n, y + noise_m * (-1) ** (n // 2))))
    return places


def test_similarity_maps_its_two_points_exactly_and_flips_pixel_y() -> None:
    p = np.array([[0.0, 0.0], [100.0, 0.0]])
    q = np.array([[10.0, 20.0], [210.0, 20.0]])
    m = similarity(p, q)
    assert apply(m, 0, 0) == pytest.approx((10, 20)) and apply(m, 100, 0) == pytest.approx((210, 20))
    assert apply(m, 0, 100) == pytest.approx((10, -180))  # pixel y down → metric y up


def test_similarity_of_coincident_pixels_is_not_plausible() -> None:
    assert not plausible(similarity(np.zeros((2, 2)), np.array([[0.0, 0.0], [1.0, 1.0]])))


def test_plausible_rejects_rotation_and_scale_outside_a_survey_sheet() -> None:
    north_up = similarity(np.array([[0.0, 0.0], [100.0, 0.0]]), np.array([[0.0, 0.0], [200.0, 0.0]]))
    upside_down = similarity(np.array([[0.0, 0.0], [100.0, 0.0]]), np.array([[0.0, 0.0], [-200.0, 0.0]]))
    too_big = similarity(np.array([[0.0, 0.0], [1.0, 0.0]]), np.array([[0.0, 0.0], [1000.0, 0.0]]))
    assert plausible(north_up) and not plausible(upside_down) and not plausible(too_big)


def test_affine_recovers_an_exact_transform() -> None:
    src = np.array([[0.0, 0.0], [1000.0, 0.0], [0.0, 1000.0], [700.0, 300.0]])
    dst = np.array([_truth(*p) for p in src])
    m = affine(src, dst)
    assert apply(m, 5000, 4000) == pytest.approx(_truth(5000, 4000))


def test_ransac_recovers_the_sheet_despite_misreads_and_a_homonym() -> None:
    places = _grid(noise_m=60)
    places.append(_place(20, (3000, 2000), (9e5, 9e5)))  # a misread: its namesake is far away
    places.append(_place(21, (900, 900), (5e4, 0.0)))
    x, y = _truth(2500, 2500)
    places.append(_place(22, (2500, 2500), (x + 20, y), (x + 4000, y)))  # a homonym: right one near

    fit = ransac(places)

    assert fit is not None
    ids = {a.place.poi.poi_id for a in fit.anchors}
    assert ids == {f"s-{n}" for n in range(12)} | {"s-22"}  # the homonym joins as an inlier, misreads do not
    homonym = next(a for a in fit.anchors if a.place.poi.poi_id == "s-22")
    assert homonym.candidate.x_m == pytest.approx(x + 20)
    assert math.dist(apply(fit.matrix, 2600, 1900), _truth(2600, 1900)) < 60  # inside the anchors


def test_ransac_never_seeds_from_names_with_several_candidates() -> None:
    x0, y0 = _truth(0, 0)
    x1, y1 = _truth(3000, 0)
    x2, y2 = _truth(0, 3000)
    ambiguous = [_place(n, xy, spot, (spot[0] + 5000, spot[1])) for n, (xy, spot) in enumerate(
        [((0, 0), (x0, y0)), ((3000, 0), (x1, y1)), ((0, 3000), (x2, y2))]
    )]  # fmt: skip
    assert ransac(ambiguous) is None


def test_ransac_needs_three_consistent_places() -> None:
    assert ransac(_grid()[:2]) is None
    assert ransac([]) is None


def test_ransac_is_deterministic() -> None:
    places = _grid(noise_m=80)
    first, second = ransac(places), ransac(places)
    assert first is not None and second is not None
    assert np.array_equal(first.matrix, second.matrix)


def test_leave_one_out_is_near_zero_on_exact_points_and_flags_an_outlier() -> None:
    places = _grid()
    fit = ransac(places)
    assert fit is not None
    assert max(leave_one_out(fit.anchors)) < 1e-6

    x, y = _truth(*places[5].poi.pixel_xy)
    places[5] = _place(5, places[5].poi.pixel_xy, (x + INLIER_M * 0.9, y))
    fit = ransac(places)
    assert fit is not None
    errors = leave_one_out(fit.anchors)
    worst = max(range(len(errors)), key=errors.__getitem__)
    assert fit.anchors[worst].place.poi.poi_id == "s-5"


def test_leave_one_out_needs_more_points_than_an_affine() -> None:
    fit = ransac(_grid())
    assert fit is not None
    with pytest.raises(ValueError, match="more than 3"):
        leave_one_out(fit.anchors[:3])
