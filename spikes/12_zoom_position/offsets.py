"""Spike 12: a matched feature minus its POI's position through the frame alone, by kind of reference.

Small features only (under ~100 m across), so a feature's centre is its mapped point. All frame-fitted sheets.

    uv run python spikes/12_zoom_position/offsets.py
"""

from __future__ import annotations

import collections
import sys
from pathlib import Path

import numpy as np
import numpy.typing as npt

from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import BBox
from urbex_mapping.common.gsi import GsiGazetteer
from urbex_mapping.common.osm import CombinedGazetteer
from urbex_mapping.common.osm_extract import OsmExtractGazetteer
from urbex_mapping.contracts.georeferenced_map import GeoreferencedMap
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.contracts.map_diff import DiffEntry, MapDiff
from urbex_mapping.contracts.raw_map_asset import read_raw_assets

sys.path.insert(0, str(Path(__file__).parent))
from rescore import sheet_mappings  # noqa: E402

SMALL_DEG = 0.001


def reference(entry: DiffEntry, ref: str, kinds: list[str]) -> str | None:
    """Which kind of evidence tied this POI to its feature; None for the ones not compared."""
    if entry.match_kind == "height":
        return "survey points"
    if entry.status == "control_point":
        return "name anchors"
    if entry.match_kind == "name":
        return "name matches"
    if entry.match_kind == "kind" and not entry.weak_match:
        return f"kind {ref.split(':')[0]} {'/'.join(sorted(kinds))}"
    return None


def main() -> None:
    st = get_settings()
    assert st.osm_extract_path is not None
    gsi = GsiGazetteer(None, st.processed_dir / "diff" / "gsi_cache")
    gazetteer = CombinedGazetteer(OsmExtractGazetteer(st.osm_extract_path), gsi)
    offsets: dict[str, list[npt.NDArray[np.float64]]] = collections.defaultdict(list)
    for asset in read_raw_assets(st.raw_dir):
        h = asset.content_hash
        geo_path = st.processed_dir / "georeference" / f"{h}.json"
        diff_path = st.processed_dir / "diff" / f"{h}.json"
        if not diff_path.exists():
            continue
        if GeoreferencedMap.model_validate_json(geo_path.read_text("utf-8")).transform_kind != "frame":
            continue
        _, frame_m, proj = sheet_mappings(asset.title)
        diff = MapDiff.model_validate_json(diff_path.read_text("utf-8"))
        ann = MapAnnotation.model_validate_json((st.processed_dir / "understanding" / f"{h}.json").read_text("utf-8"))
        pois = {p.poi_id: p for p in ann.pois}
        lons = [q[0] for q in diff.footprint_lonlat]
        lats = [q[1] for q in diff.footprint_lonlat]
        area = BBox(min(lons) - 0.01, min(lats) - 0.01, max(lons) + 0.01, max(lats) + 0.01)
        features = {f.ref: f for f in gazetteer.features(area)}
        for entry in diff.entries:
            if entry.match is None or entry.poi_id is None or entry.match.ref not in features:
                continue
            feature = features[entry.match.ref]
            w, s, e, n = feature.bounds
            key = reference(entry, feature.ref, list(feature.kinds))
            if key is None or e - w >= SMALL_DEG or n - s >= SMALL_DEG:
                continue
            offsets[key].append(np.array(proj.to_m(*feature.lonlat)) - frame_m(*pois[entry.poi_id].pixel_xy))
    for key, rows in sorted(offsets.items(), key=lambda kv: -len(kv[1])):
        v = np.array(rows)
        print(f"{key:<36} n={len(v):>3}  median N {np.median(v[:, 1]):5.0f} m  E {np.median(v[:, 0]):5.0f} m")


if __name__ == "__main__":
    main()
