"""Write the stage 4 acceptance fixture: today's OSM features around spike 07's sheet, from the Geofabrik extract.

Every feature of a known kind (not only named ones, as in stage 3's fixture: stage 4 compares by kind too) in the
printed frame + 0.005°, coordinates to 6 decimals (~10 cm). Reads `data/osm/<URBEX_OSM_EXTRACT>`; no network.

    uv run python -m tests.acceptance.record_diff_fixture
"""

from __future__ import annotations

import json

from tests.fakes import FIXTURES
from urbex_mapping.common.config import get_settings
from urbex_mapping.common.geo import BBox, tokyo_to_wgs84
from urbex_mapping.common.osm_extract import OsmExtractGazetteer

FRAME = FIXTURES / "georeference" / "stanford_xk687yp0207" / "frame.json"
OUT = FIXTURES / "diff" / "stanford_xk687yp0207"
PAD_DEG = 0.005  # ~500 m: the largest radius on this sheet is ~400 m; the file stays under the 1 MB hook


def main() -> None:
    extract = get_settings().osm_extract_path
    assert extract is not None, "set URBEX_OSM_EXTRACT"
    frame = json.loads(FRAME.read_text("utf-8"))
    corners = [
        tokyo_to_wgs84(lon, lat) for lon in (frame["lon_w"], frame["lon_e"]) for lat in (frame["lat_s"], frame["lat_n"])
    ]
    area = BBox(
        min(c[0] for c in corners) - PAD_DEG,
        min(c[1] for c in corners) - PAD_DEG,
        max(c[0] for c in corners) + PAD_DEG,
        max(c[1] for c in corners) + PAD_DEG,
    )
    gazetteer = OsmExtractGazetteer(extract)
    features = gazetteer.features(area)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "osm_features.json").write_text(
        json.dumps(
            {
                "source": gazetteer.source_version,
                "area": area.as_tuple(),
                "features": [f.model_dump(mode="json") for f in features],
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ),
        "utf-8",
    )
    print(f"{len(features)} features from {gazetteer.source_version} -> {OUT}")


def _rounded(feature: dict[str, object]) -> dict[str, object]:
    return {k: [round(v, 6) for v in value] if k in ("lonlat", "bounds") and isinstance(value, list) else value
            for k, value in feature.items()}  # fmt: skip


if __name__ == "__main__":
    main()
