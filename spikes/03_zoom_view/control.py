"""Spike 03 control: a 3rd native-scale pass (same input, re-asked) instead of the zoom view.

uv run python -u spikes/03_zoom_view/control.py g0
"""

import json
import sys

sys.path.insert(0, "spikes/03_zoom_view")
sys.path.insert(0, ".")
import run as s  # noqa: E402

from urbex_mapping.understanding.annotate import Annotator

r = sys.argv[1]
cache = s.ResponseCache(s.PROCESSED / "spike02" / "compare" / f"llm_cache_{r}")
llm = s.ClaudeCli("opus", effort="medium")
for name, filename in s.IMAGES.items():
    raw = s.PROCESSED / "spike02" / "compare" / "raw" / name
    asset = s.store_understanding_fixture(raw, filename, source_ref=f"compare:{name}")
    s._STUB = asset
    pois = Annotator(llm, cache, passes=3).annotate(asset, raw / asset.local_path).pois
    print(
        r,
        name,
        json.dumps(
            {
                "B3 all 3": s.score(name, s.with_accept_rule(pois, 1.0)),
                "B3 2 of 3": s.score(name, s.with_accept_rule(pois, 2 / 3)),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )
