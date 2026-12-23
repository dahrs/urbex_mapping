"""A local metric frame (metres east/north of an origin) for fitting and distances: degrees are not isotropic.

Equirectangular around the origin: over a map sheet (~10–20 km) the error is far below a label's
offset from its feature (~100 m), and any transform fitted in metres stays affine in degrees.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from urbex_mapping.common.geo import BBox

M_PER_DEG_LAT = 111_320.0


@dataclass(frozen=True)
class LocalProjection:
    lon0: float
    lat0: float

    @classmethod
    def centred_on(cls, bbox: BBox) -> LocalProjection:
        return cls((bbox.west + bbox.east) / 2, (bbox.south + bbox.north) / 2)

    @property
    def m_per_deg_lon(self) -> float:
        return M_PER_DEG_LAT * math.cos(math.radians(self.lat0))

    def to_m(self, lon: float, lat: float) -> tuple[float, float]:
        return (lon - self.lon0) * self.m_per_deg_lon, (lat - self.lat0) * M_PER_DEG_LAT

    def to_lonlat(self, x_m: float, y_m: float) -> tuple[float, float]:
        return self.lon0 + x_m / self.m_per_deg_lon, self.lat0 + y_m / M_PER_DEG_LAT
