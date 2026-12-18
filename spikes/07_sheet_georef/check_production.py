"""Spike 07, part 3: production stage 3 (`urbex_mapping.georeference`) on the spike's sheet, scored like georef.py.

The gazetteer is spike 08's cached Overpass answers (the sheet + ~1 km, all six production queries): no new
requests. The prior handed to stage 3 is still the default ~35 km region; only features inside the cache exist.

uv run python -u spikes/07_sheet_georef/check_production.py [annotation file name]
"""

from __future__ import annotations

import importlib.util
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import FakeGazetteer, store_raw_asset  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.common.geo import BBox  # noqa: E402
from urbex_mapping.common.logging import configure_logging  # noqa: E402
from urbex_mapping.common.osm import QUERIES, parse_elements  # noqa: E402
from urbex_mapping.contracts.map_annotation import MapAnnotation  # noqa: E402
from urbex_mapping.georeference.georeference import Georeferencer, file_hash  # noqa: E402

spec = importlib.util.spec_from_file_location("g7", Path(__file__).with_name("georef.py"))
assert spec and spec.loader
g7 = importlib.util.module_from_spec(spec)
sys.modules["g7"] = g7
spec.loader.exec_module(g7)


def main() -> None:
    settings = get_settings()
    configure_logging(settings)
    file_name = sys.argv[1] if len(sys.argv) > 1 else "annotation.json"
    path = g7.OUT / file_name
    annotation = MapAnnotation.model_validate_json(path.read_text("utf-8"))
    from PIL import Image

    with Image.open(g7.OUT / "stf_xk687yp0207_7320.jpg") as image:
        asset = store_raw_asset(g7.OUT / "raw", image.convert("RGB"), source_ref="stanford:xk687yp0207:half")
    elements: dict[str, dict[str, object]] = {}
    for name in QUERIES:
        for e in json.loads((g7.OUT / f"osm_part_{name}.json").read_text("utf-8"))["elements"]:
            elements[f"{e['type']}/{e['id']}"] = e
    gazetteer = FakeGazetteer(parse_elements(list(elements.values())))
    result = Georeferencer(gazetteer).georeference(
        annotation, file_hash(path), asset, BBox.parse(settings.georef_prior_bbox)
    )
    assert result.pixel_to_lonlat is not None
    a, b, c, d, e, f = result.pixel_to_lonlat
    errors = []
    for gx in np.linspace(0.02, 0.98, 25):
        for gy in np.linspace(0.02, 0.98, 25):
            px, py = g7.frame_px(gx, gy)
            lat, lon = g7.frame_wgs84(px, py)
            fl, fa = a * px + b * py + c, d * px + e * py + f
            errors.append(math.dist(g7.to_m(fa, fl), g7.to_m(lat, lon)))
    err = np.array(errors)
    print(
        f"{file_name}: quality={result.quality} anchors={len(result.control_points)} "
        f"loo_p90={result.holdout_error_m_p90} "
        f"error median {np.median(err):.0f} m, p90 {np.percentile(err, 90):.0f} m, max {err.max():.0f} m"
    )


if __name__ == "__main__":
    main()
