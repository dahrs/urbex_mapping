"""Spike 12 re-scored: metres from the matched feature, through the sheet's fit and through its frame alone.

uv run python spikes/12_zoom_position/rescore.py "京都近傍 14" "京都近傍 7"
"""

from __future__ import annotations

import json
import sys
from collections.abc import Callable
from pathlib import Path

import numpy as np
import numpy.typing as npt

from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import frame_corners_wgs84
from urbex_mapping.common.projection import LocalProjection
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap
from urbex_mapping.contracts.raw_map_asset import read_raw_assets
from urbex_mapping.georeference.frame import _UNIT_SQUARE, _homography, _project

Vec = npt.NDArray[np.float64]
ToMetres = Callable[[float, float], Vec]


def sheet_mappings(title: str) -> tuple[ToMetres, ToMetres, LocalProjection]:
    """Pixel → local metres through the stage 3 fit, and through the printed frame alone (no names shift)."""
    st = get_settings()
    asset = next(x for x in read_raw_assets(st.raw_dir) if x.title.endswith(title))
    path = st.processed_dir / "georeference" / f"{asset.content_hash}.json"
    geo = GeoreferencedMap.model_validate_json(path.read_text("utf-8"))
    assert geo.pixel_to_lonlat is not None and geo.frame_check is not None
    a, b, c, d, e, f = geo.pixel_to_lonlat
    truth = frame_corners_wgs84(asset.catalogue_extent)
    to_unit = _homography(geo.frame_check.corners_px, _UNIT_SQUARE)
    proj = LocalProjection(*truth["tl"])

    def fit_m(px: float, py: float) -> Vec:
        return np.array(proj.to_m(a * px + b * py + c, d * px + e * py + f))

    def frame_m(px: float, py: float) -> Vec:
        u, v = _project(to_unit, px, py)
        top = np.add(np.multiply(truth["tl"], 1 - u), np.multiply(truth["tr"], u))
        bottom = np.add(np.multiply(truth["bl"], 1 - u), np.multiply(truth["br"], u))
        return np.array(proj.to_m(*np.add(top * (1 - v), bottom * v)))

    return fit_m, frame_m, proj


def main(titles: list[str]) -> None:
    for title in titles:
        fit_m, frame_m, _ = sheet_mappings(title)
        results = Path(__file__).parent / f"results-{title.replace(' ', '_')}.json"
        rows = [r for r in json.loads(results.read_text("utf-8")) if r["zoom_xy"]]
        print(f"== {title} (n={len(rows)})")
        for kind in ("all", "height", "name"):
            sub = [r for r in rows if kind == "all" or r["match"] == kind]
            # The feature's position comes back through the fit it was projected with.
            features = [fit_m(*r["feature_xy"]) for r in sub]
            for label, to_m in (("names-shifted fit", fit_m), ("frame only", frame_m)):
                before = np.array(
                    [np.linalg.norm(ft - to_m(*r["stage2_xy"])) for ft, r in zip(features, sub, strict=True)]
                )
                offsets = np.array([ft - to_m(*r["zoom_xy"]) for ft, r in zip(features, sub, strict=True)])
                after = np.linalg.norm(offsets, axis=1)
                print(
                    f"{kind:<6} n={len(sub):>2} {label:<18}"
                    f" stage2 med {np.median(before):4.0f} p90 {np.percentile(before, 90):4.0f}"
                    f" | zoom med {np.median(after):4.0f} p90 {np.percentile(after, 90):4.0f}"
                    f" | closer {np.mean(after < before):4.0%}"
                    f" | zoom resid E {np.median(offsets[:, 0]):4.0f} N {np.median(offsets[:, 1]):4.0f}"
                )


if __name__ == "__main__":
    main(sys.argv[1:])
