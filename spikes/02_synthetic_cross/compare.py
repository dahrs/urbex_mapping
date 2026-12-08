"""Compare models × reasoning effort on stage 2 with known answers (uses quota; replies cached, resumable).

Images (all in data/fixtures/understanding/): the two synthetic × maps (exact truth) and the real
Momoyama NDL crop (5 hand-checked places). Each config runs the real Annotator, 2 passes. Usage:

    uv run python -u spikes/02_synthetic_cross/compare.py [--models opus,sonnet,haiku] [--efforts low,medium,high]

Writes data/processed/understanding/spike02/compare/results.json and prints a table.
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import time
from collections.abc import Sequence
from pathlib import Path
from typing import Any, cast

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from tests.fakes import load_ground_truth, match_ground_truth, store_understanding_fixture  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli, ClaudeReply, Effort  # noqa: E402
from urbex_mapping.common.config import get_settings  # noqa: E402
from urbex_mapping.contracts.map_annotation import ICON_GROUPS, MapAnnotation  # noqa: E402
from urbex_mapping.understanding.annotate import Annotator  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[2] / "data" / "fixtures" / "understanding"
CROSS_PX = (613, 377)
CROSS_LABEL = "黑石砦址"
# Hand-labelled truth and matcher, shared with tests/acceptance/test_understanding.py.
MOMOYAMA = load_ground_truth("momoyama")
IMAGES = {
    "terrain_only": "synthetic_cross_terrain_only.jpg",
    "on_map": "synthetic_cross_on_map.jpg",
    "momoyama": "ndl_1118645_6_momoyama_1024.jpg",
}


class Timing:
    def __init__(self, inner: ClaudeCli) -> None:
        self.inner = inner
        self.calls = 0
        self.seconds = 0.0
        self.output_tokens = 0

    @property
    def model(self) -> str:
        return self.inner.model

    def ask(self, text: str, images: Sequence[bytes] = (), *, system: str | None = None) -> ClaudeReply:
        start = time.monotonic()
        reply = self.inner.ask(text, images, system=system)
        self.calls += 1
        self.seconds += time.monotonic() - start
        self.output_tokens += reply.output_tokens
        return reply


def score_cross(annotation: MapAnnotation) -> dict[str, Any]:
    near = sorted(annotation.pois, key=lambda p: math.dist(p.pixel_xy, CROSS_PX))
    hit = near[0] if near and math.dist(near[0].pixel_xy, CROSS_PX) <= 30 else None
    return {
        "pois": len(annotation.pois),
        "found": hit is not None,
        "error_px": round(math.dist(hit.pixel_xy, CROSS_PX), 1) if hit else None,
        "label": hit.label_text if hit else None,
        "label_exact": bool(hit and hit.label_text == CROSS_LABEL),
        "group_historic": bool(hit and ICON_GROUPS[hit.icon_class] == "historic"),
        "confidence": hit.confidence if hit else None,
        "description": hit.description if hit else None,
    }


def score_momoyama(annotation: MapAnnotation) -> dict[str, Any]:
    """located = a POI of the right kind near the place; read = and its label is right too."""
    found = match_ground_truth(annotation, MOMOYAMA)
    located = [p for p in MOMOYAMA if found[p.label] is not None]
    read = [p for p in located if p.reads(found[p.label])]
    errors = [min(math.dist(poi.pixel_xy, a) for a in p.anchors) for p in MOMOYAMA if (poi := found[p.label])]
    return {
        "pois": len(annotation.pois),
        "located": f"{len(located)}/{len(MOMOYAMA)}",
        "read": f"{len(read)}/{len(MOMOYAMA)}",
        "missed": [p.label for p in MOMOYAMA if found[p.label] is None],
        "misread": [p.label for p in located if p not in read],
        "mean_error_px": round(sum(errors) / len(errors), 1) if errors else None,
        "auto_accepted": sum(p.review_status == "auto_accepted" for p in annotation.pois),
        "readings": {label: poi.label_text for label, poi in found.items() if poi is not None},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--models", default="opus,sonnet,haiku")
    parser.add_argument("--efforts", default="low,medium,high")
    parser.add_argument("--runs", default="r0", help="repeat tags; each gets its own cache, so fresh model calls")
    args = parser.parse_args()

    out_dir = get_settings().processed_dir / "understanding" / "spike02" / "compare"
    results_path = out_dir / "results.json"
    results: dict[str, Any] = json.loads(results_path.read_text()) if results_path.exists() else {}
    for run, model, effort in (
        (r, m, e) for r in args.runs.split(",") for m in args.models.split(",") for e in args.efforts.split(",")
    ):
        cache = ResponseCache(out_dir / ("llm_cache" if run == "r0" else f"llm_cache_{run}"))
        llm = Timing(ClaudeCli(model, effort=cast(Effort, effort)))
        config: dict[str, Any] = {}
        try:
            for name, filename in IMAGES.items():
                raw = out_dir / "raw" / name
                asset = store_understanding_fixture(raw, filename, source_ref=f"compare:{name}")
                annotation = Annotator(llm, cache, passes=2).annotate(asset, raw / asset.local_path)
                (out_dir / "annotations").mkdir(parents=True, exist_ok=True)
                (out_dir / "annotations" / f"{llm.model.replace('/', '_')}_{run}_{name}.json").write_text(
                    annotation.model_dump_json(indent=1), encoding="utf-8"
                )
                config[name] = score_momoyama(annotation) if name == "momoyama" else score_cross(annotation)
        except RuntimeError as err:  # e.g. a model that rejects --effort: record it, try the next config
            config["error"] = str(err)[:300]
        config["live_calls"] = llm.calls
        config["live_seconds"] = round(llm.seconds)
        config["output_tokens"] = llm.output_tokens
        results[f"{llm.model}#{run}"] = config
        results_path.write_text(json.dumps(results, ensure_ascii=False, indent=1), encoding="utf-8")
        print(llm.model, run, json.dumps(config, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
