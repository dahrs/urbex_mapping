"""Spike 07, part 4: the Geofabrik extract against the Overpass answers this spike cached (2026-12-17).

Same sheet, same area (the extent of spike 08's six cached Overpass parts), same selection rules: which
features does each source have, and does production stage 3 fit the sheet as well from the extract?
Reads `data/osm/<URBEX_OSM_EXTRACT>`; no network.

uv run python -u spikes/07_sheet_georef/check_extract.py
"""

from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.acceptance.test_georeference import _DIR, _REGION, _asset, _project, _tokyo_to_wgs84, _truth  # noqa: E402
from tests.fakes import FakeGazetteer  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.common.geo import BBox  # noqa: E402
from urbex_mapping.common.osm import QUERIES, OsmFeature, parse_elements  # noqa: E402
from urbex_mapping.common.osm_extract import OsmExtractGazetteer  # noqa: E402
from urbex_mapping.contracts.map_annotation import MapAnnotation  # noqa: E402
from urbex_mapping.georeference.georeference import Georeferencer  # noqa: E402
from urbex_mapping.georeference.projection import LocalProjection  # noqa: E402

SPIKE = get_settings().processed_dir / "understanding" / "spike07"


def _overpass() -> list[OsmFeature]:
    elements: dict[str, dict[str, object]] = {}
    for name in QUERIES:
        for e in json.loads((SPIKE / f"osm_part_{name}.json").read_text("utf-8"))["elements"]:
            elements[f"{e['type']}/{e['id']}"] = e
    return parse_elements(list(elements.values()))


def _errors(gazetteer: FakeGazetteer, annotation: MapAnnotation) -> tuple[int, float, float, float]:
    """(anchors, median, p90, worst) error in metres against the printed corners, as the acceptance test."""
    import numpy as np

    result = Georeferencer(gazetteer).georeference(annotation, "x", _asset(annotation), _REGION)
    assert result.pixel_to_lonlat is not None, result.quality_reasons
    a, b, c, d, e, f = result.pixel_to_lonlat
    frame = json.loads((_DIR / "frame.json").read_text("utf-8"))
    to_tokyo, to_px = _truth(frame)
    metres = LocalProjection(135.81, 34.958)
    errors = []
    for gx in np.linspace(0.02, 0.98, 25):
        for gy in np.linspace(0.02, 0.98, 25):
            tokyo = (
                frame["lon_w"] + gx * (frame["lon_e"] - frame["lon_w"]),
                frame["lat_n"] + gy * (frame["lat_s"] - frame["lat_n"]),
            )
            px, py = _project(to_px, *tokyo)
            true = _tokyo_to_wgs84(*_project(to_tokyo, px, py))
            fitted = (a * px + b * py + c, d * px + e * py + f)
            errors.append(float(np.hypot(*np.subtract(metres.to_m(*fitted), metres.to_m(*true)))))
    return (
        len(result.control_points),
        float(np.median(errors)),
        float(np.percentile(errors, 90)),
        max(errors),
    )


def main() -> None:
    settings = get_settings()
    assert settings.osm_extract_path is not None
    overpass = _overpass()
    # Spike 08's query area: the printed frame in WGS84, padded 0.01° (candidates.py).
    frame = json.loads((_DIR / "frame.json").read_text("utf-8"))
    corners = [
        _tokyo_to_wgs84(lon, lat)
        for lon in (frame["lon_w"], frame["lon_e"])
        for lat in (frame["lat_s"], frame["lat_n"])
    ]
    pad = 0.01
    area = BBox(
        min(c[0] for c in corners) - pad,
        min(c[1] for c in corners) - pad,
        max(c[0] for c in corners) + pad,
        max(c[1] for c in corners) + pad,
    )
    extract = OsmExtractGazetteer(settings.osm_extract_path).features(area)
    by_ref_o, by_ref_e = {f.ref: f for f in overpass}, {f.ref: f for f in extract}
    both = by_ref_o.keys() & by_ref_e.keys()
    only_o, only_e = by_ref_o.keys() - by_ref_e.keys(), by_ref_e.keys() - by_ref_o.keys()
    print(f"area {area.as_tuple()}")
    print(f"overpass {len(overpass)}, extract {len(extract)}, both {len(both)}")
    print(f"only overpass {len(only_o)}: {Counter(r.split('/')[0] for r in only_o)}")
    print(f"only extract {len(only_e)}: {Counter(r.split('/')[0] for r in only_e)}")
    print("  e.g. only overpass:", [(r, by_ref_o[r].name, by_ref_o[r].kinds) for r in sorted(only_o)[:8]])
    print("  e.g. only extract:", [(r, by_ref_e[r].name, by_ref_e[r].kinds) for r in sorted(only_e)[:8]])
    moved = [
        r for r in both if max(abs(p - q) for p, q in zip(by_ref_o[r].lonlat, by_ref_e[r].lonlat, strict=True)) > 1e-5
    ]
    print(f"in both, centre differs > 1e-5°: {len(moved)}")

    annotation = MapAnnotation.model_validate_json((_DIR / "annotation.json").read_text("utf-8"))
    for name, features in (("overpass", overpass), ("extract", extract)):
        anchors, median, p90, worst = _errors(FakeGazetteer(features), annotation)
        print(f"{name:9s} anchors {anchors}, median {median:.0f} m, p90 {p90:.0f} m, worst {worst:.0f} m")


if __name__ == "__main__":
    main()
