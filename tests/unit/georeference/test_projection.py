from __future__ import annotations

import pytest

from urbex_mapping.common.geo import BBox
from urbex_mapping.georeference.projection import LocalProjection


def test_local_projection_round_trips_and_is_centred_on_the_box() -> None:
    p = LocalProjection.centred_on(BBox(135.6, 34.8, 136.0, 35.2))
    assert (p.lon0, p.lat0) == pytest.approx((135.8, 35.0))
    assert p.to_m(135.8, 35.0) == (0.0, 0.0)
    assert p.to_lonlat(*p.to_m(135.71, 35.13)) == pytest.approx((135.71, 35.13))


def test_local_projection_uses_metres_east_and_north() -> None:
    p = LocalProjection(135.8, 35.0)
    east, north = p.to_m(135.81, 35.01)
    assert east == pytest.approx(911.9, abs=1)  # 0.01° of longitude at 35° N
    assert north == pytest.approx(1113.2, abs=1)
