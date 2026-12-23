"""Write the stage 3 acceptance fixture from spike 07's outputs (no network: spike 08's cached Overpass answers).

The fixture keeps the sheet's annotation and only the OSM features whose name could match one of its labels
(the rest can never become an anchor), plus the printed frame used as truth.

    uv run python -m tests.acceptance.record_georeference_fixture
"""

from __future__ import annotations

import json

from tests.fakes import FIXTURES
from urbex_mapping.common.cjk import name_matches
from urbex_mapping.common.config import get_settings
from urbex_mapping.common.osm import QUERIES, parse_elements
from urbex_mapping.contracts.map_annotation import MapAnnotation
from urbex_mapping.georeference.anchors import is_anchor_label

SPIKE = get_settings().processed_dir / "understanding" / "spike07"
OUT = FIXTURES / "georeference" / "stanford_xk687yp0207"
# Spike 07's measured map corners (full-scan px) and printed lon/lat (Tokyo datum); the annotation is of the
# half-size scan.
FRAME = {
    "scale_to_annotation": 0.5,
    "corners_px": {"tl": [2271, 1280], "tr": [13047, 1308], "bl": [2192, 10029], "br": [12995, 10054]},
    "lon_w": 135 + 45 / 60 + 10.4 / 3600,
    "lon_e": 135 + 52 / 60 + 40.4 / 3600,
    "lat_n": 35.0,
    "lat_s": 34 + 55 / 60,
    "datum": "tokyo",
}


def main() -> None:
    annotation = MapAnnotation.model_validate_json((SPIKE / "annotation.json").read_text("utf-8"))
    elements: dict[str, dict[str, object]] = {}
    for name in QUERIES:
        for e in json.loads((SPIKE / f"osm_part_{name}.json").read_text("utf-8"))["elements"]:
            elements[f"{e['type']}/{e['id']}"] = e
    features = parse_elements(list(elements.values()))
    labels = [p.label_text or "" for p in annotation.pois if is_anchor_label(p)]
    kept = [f for f in features if f.name and any(name_matches(label, f.name) for label in labels)]
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "annotation.json").write_text(annotation.model_dump_json(indent=1), "utf-8")
    (OUT / "osm_features.json").write_text(
        json.dumps([f.model_dump(mode="json") for f in kept], ensure_ascii=False, indent=0), "utf-8"
    )
    (OUT / "frame.json").write_text(json.dumps(FRAME, indent=1), "utf-8")
    print(f"{len(kept)} of {len(features)} features kept -> {OUT}")


if __name__ == "__main__":
    main()
