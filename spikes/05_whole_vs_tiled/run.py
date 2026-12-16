"""Spike 05: at full resolution, is it the tiling or the big lettering that reads worse? (uses quota, cached)

Spike 04 read more key places from the 800 px (1.5× shrunk) crops than from the 1200 px originals.
At 1200 px production tiles each crop into four overlapping 1024 px crops; at 800 px it is one image.

- T: 1200 px, production tiling (spike 04's 1× run, cached).
- W: 1200 px sent whole, 2 passes (only the pass salt differs, as at 800 px). Lettering stays large.
- S: 800 px (spike 04's 1.5× run, cached), plus a repeat (W and S each get a second run, salt "r2").

W ≈ T → the lettering size is what matters; W ≈ S → the tiling is.

    uv run python -u spikes/05_whole_vs_tiled/run.py
"""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

from PIL import Image

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from tests.fakes import store_raw_asset  # noqa: E402
from urbex_mapping.common.claude_cli import ClaudeCli  # noqa: E402
from urbex_mapping.contracts.raw_map_asset import RawMapAsset  # noqa: E402
from urbex_mapping.understanding.extract import ResponseCache, detect_pois  # noqa: E402
from urbex_mapping.understanding.merge import PageDetection, merge_detections  # noqa: E402


def _load(name: str, path: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, ROOT / path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


spike03 = _load("spike03", "spikes/03_zoom_view/run.py")
spike04 = _load("spike04", "spikes/04_quality_ladder/run.py")
OUT = spike04.OUT.parent / "spike05"


def whole(page: Image.Image, asset: RawMapAsset, llm: ClaudeCli, cache: ResponseCache, run: str) -> list[PageDetection]:
    """2 passes over the page as one image (salts as production's when run is empty)."""
    suffix = f"-{run}" if run else ""
    return [
        PageDetection(p, 0, d.x, d.y, d)
        for p in range(2)
        for d in detect_pois(page, asset, llm, cache, salt=f"pass{p}{suffix}")
    ]


def main() -> None:
    llm = ClaudeCli("opus", effort="medium")
    cache = ResponseCache(spike04.OUT / "llm_cache")  # T and S replay from spike 04
    places = spike04.osm_places()
    results: dict[str, Any] = {}
    totals: dict[str, dict[str, int]] = {}
    for cid, origin in spike04.CROPS.items():
        inside = [
            q for q in places
            if origin[0] <= q["px"] < origin[0] + spike04.CROP_PX and origin[1] <= q["py"] < origin[1] + spike04.CROP_PX
        ]  # fmt: skip
        keys = spike04.key_places(inside)
        crop = spike04.fetch_crop(origin)
        for factor in (1.0, 1.5):
            page = spike04.degraded(crop, factor)
            raw = spike04.OUT / "raw" / f"{cid}_x{factor}"
            asset = store_raw_asset(
                raw, page, source_ref=f"spike04:{cid}:x{factor}", title=spike04.TITLE, edition_year=spike04.YEAR
            )
            prefix = asset.content_hash[:12]
            views: dict[str, list[PageDetection]] = {}
            if factor == 1.0:
                views["T"] = spike03.baseline_detections(page, asset, llm, cache)
                views["W"] = whole(page, asset, llm, cache, "")
                views["W r2"] = whole(page, asset, llm, cache, "r2")
            else:
                views["S"] = whole(page, asset, llm, cache, "")  # identical to production at 800 px
                views["S r2"] = whole(page, asset, llm, cache, "r2")
            for view, dets in views.items():
                s = spike04.score(merge_detections(dets, passes=2, id_prefix=prefix), origin, factor, places, keys)
                results[f"{cid} {view}"] = s
                t = totals.setdefault(view, {"key_read": 0, "verified": 0, "accepted": 0, "keys": 0})
                for k in t:
                    t[k] += s[k]
                print(
                    cid,
                    view,
                    {k: s[k] for k in ("accepted", "verified", "key_read", "keys")},
                    s["unverified"],
                    flush=True,
                )
    print(json.dumps(totals, ensure_ascii=False), flush=True)
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "results.json").write_text(
        json.dumps({"runs": results, "totals": totals}, ensure_ascii=False, indent=1), "utf-8"
    )


if __name__ == "__main__":
    main()
